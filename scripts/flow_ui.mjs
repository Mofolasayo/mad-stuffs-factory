#!/usr/bin/env node
import { execFile } from 'node:child_process';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { promisify } from 'node:util';
import puppeteer from 'puppeteer-core';

const execFileAsync = promisify(execFile);

const FLOW_HOME = 'https://flow.google.com/?pli=1';
const FLOW_PROJECT = /^https:\/\/flow\.google\.com\/project\/[^/?#]+/;
const DEBUG_DIR = process.env.FLOW_CHROME_USER_DATA_DIR
  || path.join(os.homedir(), 'Library', 'Application Support', 'Google', 'Chrome');
const DEBUG_MARKER = path.join(DEBUG_DIR, 'DevToolsActivePort');
const BUTTONS = 'button,[role="button"],[role="radio"],[role="menuitem"],[role="option"],label,[aria-label]';
const TEXT_TARGETS = BUTTONS + ',a,span,div';
const GENERATION_TIMEOUT_MS = 25 * 60 * 1000;
const PROTOCOL_TIMEOUT_MS = 120 * 1000;
const CONNECT_TIMEOUT_MS = 35 * 1000;
const VEO_LITE_PATTERN = /^Veo\s+3\.1(?:\s*-\s*|\s+)Lite$/i;
const VEO_LITE_CONTAINS = /Veo\s+3\.1(?:\s*-\s*|\s+)Lite/i;
const OMNI_FLASH_PATTERN = /^Omni\s+1\.2(?:\s*-\s*|\s+)Flash$/i;
const OMNI_FLASH_CONTAINS = /Omni\s+1\.2(?:\s*-\s*|\s+)Flash/i;
let currentStage = 'connecting to Chrome';

class FlowAutomationError extends Error { }

function delay(ms) {
  return new Promise(resolve => setTimeout(resolve, ms));
}

function isRelevantFlowTarget(target) {
  // Skip unrelated user tabs, extensions, iframes, and workers so Puppeteer never stalls attaching to 100+ background tabs.
  const type = target.type();
  if (type === 'browser') return true;
  const url = target.url();
  const isFlowOrBlank = url === 'about:blank'
    || url.startsWith('https://flow.google.com/')
    || url.startsWith('https://accounts.google.com/');
  if (type === 'page') return !url || isFlowOrBlank;
  if (type === 'tab' || type === 'iframe') return isFlowOrBlank;
  return false;
}

async function connectChrome() {
  currentStage = 'reading the Chrome debugging marker';
  let contents;
  try {
    contents = await fs.readFile(DEBUG_MARKER, 'utf8');
  } catch {
    throw new FlowAutomationError(
      'Chrome remote debugging is not available to the runner. Keep signed-in Chrome open and enable remote debugging at chrome://inspect/#remote-debugging.',
    );
  }
  const lines = contents.split(/\r?\n/).map(line => line.trim()).filter(Boolean);
  const port = Number(lines[0]);
  const wsPath = lines[1];
  if (!Number.isInteger(port) || port < 1 || port > 65535 || !/^\/devtools\/browser\//.test(wsPath || '')) {
    throw new FlowAutomationError(
      'Chrome remote debugging did not provide a usable browser endpoint. Check chrome://inspect/#remote-debugging.',
    );
  }
  const expectedPort = process.env.FLOW_DEBUG_PORT;
  if (expectedPort && Number(expectedPort) !== port) {
    throw new FlowAutomationError(
      'Chrome remote debugging now uses a different port. Remove the FLOW_DEBUG_PORT override and retry.',
    );
  }
  const endpoint = 'ws://127.0.0.1:' + port + wsPath;
  for (let attempt = 1; attempt <= 2; attempt++) {
    currentStage = 'attaching to the signed-in Chrome session';
    let timer;
    // Avoid Puppeteer targetFilter here because Chrome 158 hangs CDP Target attach when many background tabs are open.
    const connectPromise = puppeteer.connect({
      browserWSEndpoint: endpoint,
      defaultViewport: null,
      protocolTimeout: PROTOCOL_TIMEOUT_MS,
    });
    try {
      const attemptTimeoutMs = attempt === 1 ? 15000 : 25000;
      return await Promise.race([
        connectPromise,
        new Promise((_, reject) => {
          timer = setTimeout(() => reject(new Error('Timed out attaching to Chrome DevTools')), attemptTimeoutMs);
        }),
      ]);
    } catch {
      // Clean up any late-resolving browser connection so its WebSocket does not linger.
      connectPromise.then(browser => browser.disconnect(), () => { });
      if (attempt < 2) {
        if (process.platform === 'darwin') {
          await execFileAsync('open', ['-g', '-a', 'Google Chrome']).catch(() => { });
        }
        await delay(1500);
        continue;
      }
      throw new FlowAutomationError(
        'Could not attach to signed-in Chrome. Keep Chrome open and enable remote debugging at chrome://inspect/#remote-debugging.',
      );
    } finally {
      clearTimeout(timer);
    }
  }
}

function flowTargets(browser, preferredUrl = '') {
  const targets = browser.targets().filter(
    target => target.type() === 'page' && target.url().startsWith('https://flow.google.com/'),
  );
  const rank = target => {
    const url = target.url();
    if (preferredUrl && url.startsWith(preferredUrl)) {
      return url.includes('/edit/') ? 1 : 0;
    }
    if (FLOW_PROJECT.test(url)) {
      return url.includes('/edit/') ? 3 : 2;
    }
    if (url === 'https://flow.google.com/' || url === 'https://flow.google.com/?pli=1') return 4;
    return 5;
  };
  return targets.sort((a, b) => rank(a) - rank(b));
}

async function clickHandle(page, handle) {
  // Avoid ElementHandle.click() because its IntersectionObserver check hangs on occluded macOS Chrome windows.
  const point = await handle.evaluate(element => {
    const initial = element.getBoundingClientRect();
    if (
      initial.top < 0 || initial.bottom > window.innerHeight
      || initial.left < 0 || initial.right > window.innerWidth
    ) {
      element.scrollIntoView({ block: 'center', inline: 'center', behavior: 'instant' });
    }
    const rect = element.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return null;
    return { x: rect.x + rect.width / 2, y: rect.y + rect.height / 2 };
  });
  if (!point) {
    throw new FlowAutomationError('Target Flow control has no clickable area.');
  }
  await page.mouse.click(point.x, point.y);
}

async function clearShortcut(page) {
  // Chromium CDP on macOS ignores synthetic Meta+KeyA select-all shortcuts, so select contents via DOM APIs before Backspace.
  const hasContent = await page.evaluate(() => {
    const active = document.activeElement;
    if (!active) return false;
    if (typeof active.select === 'function' && 'value' in active) {
      if (!active.value) return false;
      active.select();
      return true;
    }
    if (active.isContentEditable || active.getAttribute('role') === 'textbox') {
      const range = document.createRange();
      range.selectNodeContents(active);
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      return Boolean((active.innerText || '').trim() || active.querySelector('.mention-chip'));
    }
    return false;
  });
  if (hasContent) {
    await page.keyboard.press('Backspace');
    return;
  }
  await page.keyboard.down('Meta');
  await page.keyboard.press('KeyA');
  await page.keyboard.up('Meta');
  await page.keyboard.press('Backspace');
}

async function visibleElement(page, patterns, selector, timeoutMs = 15000, rootSelector = null) {
  const deadline = Date.now() + timeoutMs;
  while (true) {
    const handle = await page.evaluateHandle(({ sources, query, root }) => {
      const scopes = root ? Array.from(document.querySelectorAll(root)) : [document];
      if (!scopes.length) return null;
      const regexes = sources.map(source => new RegExp(source, 'i'));
      const nodes = scopes.flatMap(scope => Array.from(scope.querySelectorAll(query)));
      const visible = nodes.filter(element => {
        const style = getComputedStyle(element);
        const rect = element.getBoundingClientRect();
        return rect.width > 0 && rect.height > 0
          && style.display !== 'none' && style.visibility !== 'hidden';
      });
      const cleanText = element => {
        const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT, {
          acceptNode(node) {
            const parent = node.parentElement;
            if (!parent) return NodeFilter.FILTER_REJECT;
            if (parent.closest('mat-icon,[aria-hidden="true"]')) return NodeFilter.FILTER_REJECT;
            return NodeFilter.FILTER_ACCEPT;
          },
        });
        const chunks = [];
        let current;
        while ((current = walker.nextNode())) {
          if (current.nodeValue) chunks.push(current.nodeValue);
        }
        return chunks.join(' ');
      };
      const labelOf = element => {
        const labelledBy = (element.getAttribute('aria-labelledby') || '')
          .split(/\s+/).filter(Boolean)
          .map(id => document.getElementById(id)?.innerText || '').join(' ');
        const labels = element.labels
          ? Array.from(element.labels).map(label => label.innerText || '').join(' ')
          : '';
        const parentLabel = element.closest('label')?.innerText || '';
        return [
          element.getAttribute('aria-label') || '',
          labelledBy,
          element.getAttribute('title') || '',
          labels,
          parentLabel,
          cleanText(element),
          element.value || '',
        ].join(' ').replace(/\s+/g, ' ').trim();
      };
      const matches = visible.filter(element => {
        const name = labelOf(element);
        return regexes.some(regex => regex.test(name));
      });
      matches.sort((a, b) => labelOf(a).length - labelOf(b).length);
      return matches[0] || null;
    }, { sources: patterns, query: selector, root: rootSelector });
    const element = handle.asElement();
    if (element) return element;
    await handle.dispose();
    if (Date.now() >= deadline) return null;
    await delay(250);
  }
}

async function control(page, patterns, options = {}) {
  const handle = await visibleElement(
    page,
    patterns,
    BUTTONS,
    options.timeoutMs ?? 15000,
    options.rootSelector ?? null,
  );
  if (!handle && options.required === false) return null;
  if (!handle) {
    throw new FlowAutomationError('Google Flow is missing an expected control: ' + patterns.join(' / '));
  }
  return handle;
}

async function clickControl(page, patterns, options = {}) {
  const handle = await control(page, patterns, options);
  if (!handle) return false;
  try {
    await clickHandle(page, handle);
  } finally {
    await handle.dispose();
  }
  return true;
}

async function clickText(page, patterns, options = {}) {
  const handle = await visibleElement(
    page,
    patterns,
    TEXT_TARGETS,
    options.timeoutMs ?? 15000,
    options.rootSelector ?? null,
  );
  if (!handle && options.required === false) return false;
  if (!handle) {
    throw new FlowAutomationError('Google Flow is missing an expected option: ' + patterns.join(' / '));
  }
  try {
    await clickHandle(page, handle);
  } finally {
    await handle.dispose();
  }
  return true;
}

async function checked(handle) {
  return handle.evaluate(element => {
    const target = element.matches('label')
      ? element.querySelector('input[type="radio"],[role="radio"]') || element
      : element;
    return target.checked === true || target.getAttribute('aria-checked') === 'true';
  });
}

async function chooseRadio(page, name) {
  const escaped = name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const handle = await visibleElement(
    page,
    ['^' + escaped + '$', '(?:^|\\s)' + escaped + '$'],
    '[role="radio"],input[type="radio"],label',
    15000,
  );
  if (!handle) {
    throw new FlowAutomationError('Google Flow did not expose the required ' + name + ' option.');
  }
  try {
    if (!(await checked(handle))) await clickHandle(page, handle);
  } finally {
    await handle.dispose();
  }
}

async function isAuthenticated(page) {
  if (page.url().startsWith('https://accounts.google.com/')) return false;
  const signIn = await visibleElement(page, ['^sign in$', 'sign in to continue'], BUTTONS, 500);
  if (signIn) {
    await signIn.dispose();
    return false;
  }
  return true;
}

async function waitForPrompt(page, timeoutMs = 30000) {
  const handle = await visibleElement(
    page,
    ['Add ingredients to the prompt box', 'Swap first and last frames', '^Settings trigger$'],
    BUTTONS,
    timeoutMs,
  );
  if (!handle) return false;
  await handle.dispose();
  return true;
}

async function isFlowPageReady(page, timeoutMs = 5000) {
  let timer;
  try {
    return await Promise.race([
      page.evaluate(() => {
        if (location.hostname !== 'flow.google.com') return false;
        const visible = Array.from(document.querySelectorAll('button,[role="button"]')).filter(element => {
          const rect = element.getBoundingClientRect();
          const style = getComputedStyle(element);
          return rect.width > 0 && rect.height > 0
            && style.display !== 'none' && style.visibility !== 'hidden';
        });
        const names = visible.map(element => [
          element.getAttribute('aria-label') || '',
          element.innerText || '',
          element.textContent || '',
        ].join(' ').replace(/\s+/g, ' ').trim());
        return names.some(name => /Add ingredients to the prompt box|Swap first and last frames|^Settings trigger$|^New project$/i.test(name));
      }).catch(() => false),
      new Promise(resolve => {
        timer = setTimeout(() => resolve(false), timeoutMs);
      }),
    ]);
  } finally {
    clearTimeout(timer);
  }
}

async function dismissFlowDialogs(page) {
  for (let step = 0; step < 5; step++) {
    const actionPoint = await page.evaluate(() => {
      const dialogs = Array.from(document.querySelectorAll('[role="dialog"],mat-dialog-container,.cdk-overlay-pane')).filter(el => {
        const r = el.getBoundingClientRect();
        if (r.width <= 0 || r.height <= 0) return false;
        return /What['’]s new|Side-by-side Tools|Get started|Release notes/i.test(el.innerText || '');
      });
      if (!dialogs.length) return null;
      const btns = dialogs.flatMap(d => Array.from(d.querySelectorAll('button,[role="button"]')));
      const pick = re => btns.find(b => {
        const r = b.getBoundingClientRect();
        const disabled = b.disabled || b.getAttribute('aria-disabled') === 'true';
        return r.width > 0 && r.height > 0 && !disabled && re.test((b.innerText || b.getAttribute('aria-label') || '').trim());
      });
      const target = pick(/^Get started$/i) || pick(/^(Close|Dismiss|Got it|Done|Skip)$/i) || pick(/^Next$/i);
      if (!target) return null;
      const r = target.getBoundingClientRect();
      return { x: r.left + r.width / 2, y: r.top + r.height / 2 };
    }).catch(() => null);
    if (!actionPoint) break;
    await page.mouse.click(actionPoint.x, actionPoint.y);
    await delay(300);
  }
}

async function openOrCreateProject(browser, projectUrl) {
  currentStage = 'opening the Flow project';
  const hasTargetUrl = Boolean(projectUrl && projectUrl.startsWith('https://flow.google.com/project/'));
  const targets = flowTargets(browser, projectUrl);
  const matchingTargets = targets.filter(target => {
    const url = target.url();
    return hasTargetUrl ? url.startsWith(projectUrl) : FLOW_PROJECT.test(url);
  });
  let page = null;
  let fallbackPage = null;
  for (const target of matchingTargets) {
    const candidate = await target.page().catch(() => null);
    if (!candidate) continue;
    if (!fallbackPage) fallbackPage = candidate;
    if (await isFlowPageReady(candidate, 3000)) {
      page = candidate;
      break;
    }
  }
  page = page || fallbackPage;
  if (!page && hasTargetUrl) {
    page = await browser.newPage();
    await page.goto(projectUrl, { waitUntil: 'domcontentloaded', timeout: 60000 });
  }
  if (page) {
    const targetUrl = (projectUrl && projectUrl.startsWith('https://flow.google.com/project/'))
      ? projectUrl
      : page.url().replace(/\/edit\/.*$/, '');
    if (page.url().includes('/edit/') || (projectUrl && !page.url().startsWith(projectUrl))) {
      await page.goto(targetUrl, { waitUntil: 'domcontentloaded', timeout: 60000 });
    }
    if (!await isAuthenticated(page)) {
      throw new FlowAutomationError('Google Flow is signed out in the connected Chrome profile.');
    }
    if (!await waitForPrompt(page)) {
      throw new FlowAutomationError('The signed-in Google Flow project did not become ready.');
    }
    currentStage = 'bringing the Flow project to the foreground';
    await page.bringToFront();
    await page.keyboard.press('Escape');
    await delay(200);
    await dismissFlowDialogs(page);
    return page;
  }

  const homeTarget = targets.find(target =>
    target.url() === 'https://flow.google.com/' || target.url() === 'https://flow.google.com/?pli=1',
  );
  page = (homeTarget ? await homeTarget.page().catch(() => null) : null) || await browser.newPage();
  await page.goto(FLOW_HOME, { waitUntil: 'domcontentloaded', timeout: 60000 });
  if (!await isAuthenticated(page)) {
    throw new FlowAutomationError('Google Flow is signed out in the connected Chrome profile.');
  }
  const newProject = await visibleElement(page, ['^New project$'], BUTTONS, 30000);
  if (!newProject) {
    throw new FlowAutomationError('Google Flow did not show its New project control.');
  }
  try {
    await clickHandle(page, newProject);
  } finally {
    await newProject.dispose();
  }
  try {
    await page.waitForFunction(() => location.pathname.includes('/project/'), { timeout: 60000 });
  } catch {
    throw new FlowAutomationError('Google Flow did not open a new project.');
  }
  if (!await waitForPrompt(page)) {
    throw new FlowAutomationError('The new Google Flow project did not become ready.');
  }
  currentStage = 'bringing the new Flow project to the foreground';
  await page.bringToFront();
  return page;
}

async function selectVideoModel(page, mode = 'Ingredients', projectUrl = '', modelName = 'Omni 1.2 Flash') {
  currentStage = 'selecting the Flow model';
  const useOmni = /Omni/i.test(modelName);
  const modelContains = useOmni ? OMNI_FLASH_CONTAINS : VEO_LITE_CONTAINS;
  const modelPattern = useOmni ? OMNI_FLASH_PATTERN : VEO_LITE_PATTERN;
  await page.keyboard.press('Escape');
  await delay(200);
  await dismissFlowDialogs(page);
  if (page.url().includes('/edit/')) {
    const targetUrl = (projectUrl && projectUrl.startsWith('https://flow.google.com/project/'))
      ? projectUrl
      : page.url().replace(/\/edit\/.*$/, '');
    await page.goto(targetUrl, { waitUntil: 'domcontentloaded', timeout: 60000 });
    await waitForPrompt(page);
  }
  await page.evaluate(() => {
    const anchor = document.querySelector('[aria-label="Settings trigger"],[role="textbox"]');
    if (anchor) anchor.scrollIntoView({ block: 'end', behavior: 'instant' });
  });
  const hasSettingsRadios = () => page.evaluate(() =>
    Array.from(document.querySelectorAll('.cdk-overlay-pane [role="radio"]')).some(el => {
      const r = el.getBoundingClientRect();
      return r.width > 0 && r.height > 0 && /\bVideo\b/i.test(el.innerText || '');
    }),
  );
  if (!await hasSettingsRadios()) {
    await clickControl(page, ['Settings trigger']);
    await delay(350);
    if (!await hasSettingsRadios()) {
      await clickControl(page, ['Settings trigger']);
      await delay(350);
    }
  }
  let model = await control(page, ['Select model family'], { required: false, timeoutMs: 10000 });
  if (!model) {
    throw new FlowAutomationError('Google Flow did not expose the model selector in Settings.');
  }
  await model.dispose();

  // Select Video mode first so Veo/Omni models and Ingredients/Frames/9:16 toggles are exposed.
  await chooseRadio(page, 'Video');
  await delay(200);

  model = await control(page, ['Select model family'], { required: false, timeoutMs: 5000 });
  if (!model) {
    throw new FlowAutomationError('Google Flow did not expose the model selector in Video mode.');
  }
  let currentModelText = '';
  try {
    currentModelText = await model.evaluate(element => (element.innerText || element.textContent || '').replace(/\s+/g, ' ').trim());
    if (!modelContains.test(currentModelText)) {
      await clickHandle(page, model);
    }
  } finally {
    await model.dispose();
  }
  if (!modelContains.test(currentModelText)) {
    const selected = await clickControl(
      page,
      [modelPattern.source],
      { required: false, timeoutMs: 8000, rootSelector: '.cdk-overlay-pane' },
    ) || await clickText(
      page,
      [modelPattern.source],
      { required: false, timeoutMs: 3000 },
    );
    if (!selected) {
      throw new FlowAutomationError(`Google Flow did not expose the ${useOmni ? 'Omni 1.2 Flash' : 'Veo 3.1 Lite'} model option.`);
    }
    await delay(250);
  }
  const modeRadio = /^frames$/i.test(mode) ? 'Frames' : 'Ingredients';
  for (const name of [modeRadio, '9:16', 'x1']) {
    await chooseRadio(page, name);
  }
  if (useOmni) {
    await clickControl(page, ['^720p$'], { required: false, rootSelector: '.cdk-overlay-pane', timeoutMs: 2500 }).catch(() => { });
  }
  await page.keyboard.press('Escape');
  await page.waitForFunction(
    () => !Array.from(document.querySelectorAll('.cdk-overlay-pane [role="radio"]')).some(el => el.getBoundingClientRect().width > 0),
    { timeout: 3000 },
  ).catch(() => { });
  await delay(200);
  if (!await waitForPrompt(page, 15000)) {
    throw new FlowAutomationError('Google Flow did not expose the prompt box after model selection.');
  }
}

async function findAssetMatchInPopover(page, referenceAsset, timeoutMs = 6000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const result = await page.evaluate(name => {
      const popover = document.querySelector('flow-add-menu-popover-content');
      if (!popover) return { state: 'no_popover' };
      const normalize = value => value.replace(/\s+/g, ' ').trim();
      const wanted = normalize(name).toLocaleLowerCase();
      const options = Array.from(popover.querySelectorAll('[role="option"]')).filter(element => {
        const style = getComputedStyle(element);
        const rect = element.getBoundingClientRect();
        return rect.width > 0 && rect.height > 0
          && style.display !== 'none' && style.visibility !== 'hidden';
      });
      const matches = [];
      for (const option of options) {
        const lines = [
          option.getAttribute('aria-label') || '',
          option.getAttribute('title') || '',
          ...(option.innerText || '').split(/\n+/),
        ].map(line => normalize(line).replace(/^@\s*/, '').trim()).filter(Boolean);
        const hit = lines.some(candidate => {
          const folded = candidate.toLocaleLowerCase();
          return folded === wanted || folded.startsWith(wanted + ' ');
        });
        if (!hit) continue;
        const rect = option.getBoundingClientRect();
        matches.push({ x: rect.x + rect.width / 2, y: rect.y + rect.height / 2 });
      }
      if (matches.length > 1) return { state: 'multiple', count: matches.length };
      if (matches.length === 1) return { state: 'found', x: matches[0].x, y: matches[0].y };
      const empty = /No assets found/i.test(popover.innerText || '');
      if (options.length > 0 || empty) return { state: 'empty' };
      return { state: 'loading' };
    }, referenceAsset);
    if (result.state === 'multiple') {
      throw new FlowAutomationError(
        'More than one Flow asset matches reference_asset "' + referenceAsset
        + '". Rename the donut video to a unique title and update config.json.',
      );
    }
    if (result.state === 'found') {
      await page.mouse.click(result.x, result.y);
      await confirmAssetSelection(page, referenceAsset);
      return true;
    }
    if (result.state === 'empty') {
      return false;
    }
    await delay(250);
  }
  return false;
}

async function confirmAssetSelection(page, expectedName = '', timeoutMs = 4500) {
  const wanted = expectedName.replace(/\s+/g, ' ').trim().toLocaleLowerCase();
  const deadline = Date.now() + timeoutMs;
  let clickedAdd = false;
  while (Date.now() < deadline) {
    const state = await page.evaluate(target => {
      const chips = document.querySelectorAll('flow-ingredient-chip').length;
      const popover = document.querySelector('flow-add-menu-popover-content');
      if (!popover) return { done: true, chips, ready: true, addPoint: null };
      const active = popover.querySelector('[role="option"].asset-item-active,[role="option"][aria-selected="true"]');
      const activeText = (active?.innerText || active?.getAttribute('aria-label') || '')
        .replace(/\s+/g, ' ').trim().toLocaleLowerCase();
      const activeMatches = !target || !active
        || activeText === target
        || activeText.startsWith(target + ' ')
        || activeText.includes(target);
      const addBtn = Array.from(popover.querySelectorAll('button,[role="button"]')).find(el => {
        const r = el.getBoundingClientRect();
        const s = getComputedStyle(el);
        return r.width > 0 && r.height > 0 && s.display !== 'none' && s.visibility !== 'hidden'
          && !el.disabled && el.getAttribute('aria-disabled') !== 'true'
          && /^Add to prompt$/i.test((el.innerText || el.textContent || '').replace(/\s+/g, ' ').trim());
      });
      if (!addBtn) return { done: false, chips, ready: activeMatches, addPoint: null };
      const r = addBtn.getBoundingClientRect();
      return {
        done: false,
        chips,
        ready: activeMatches,
        addPoint: { x: r.left + r.width / 2, y: r.top + r.height / 2 },
      };
    }, wanted);
    if (state.chips > 0) return true;
    if (state.done) return false;
    if (state.addPoint && state.ready && !clickedAdd) {
      await page.mouse.click(state.addPoint.x, state.addPoint.y);
      clickedAdd = true;
    }
    await delay(250);
  }
  return false;
}

async function searchAssetsInput(page, value) {
  const searchPoint = await page.evaluate(() => {
    const input = document.querySelector('flow-add-menu-popover-content input[aria-label="Search assets"]');
    if (!input) return null;
    const rect = input.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return null;
    return { x: rect.x + rect.width / 2, y: rect.y + rect.height / 2 };
  });
  if (!searchPoint) return;
  await page.mouse.click(searchPoint.x, searchPoint.y);
  await clearShortcut(page);
  if (value) await page.keyboard.type(value, { delay: 20 });
  await delay(500);
}

async function selectAssetsTab(page, tabPatternSource) {
  const tabPoint = await page.evaluate(source => {
    const regex = new RegExp(source, 'i');
    const tab = Array.from(document.querySelectorAll('flow-add-menu-popover-content [role="tab"]'))
      .find(element => regex.test((element.innerText || '').trim()));
    if (!tab || tab.getAttribute('aria-selected') === 'true') return null;
    const rect = tab.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return null;
    return { x: rect.x + rect.width / 2, y: rect.y + rect.height / 2 };
  }, tabPatternSource);
  if (tabPoint) {
    await page.mouse.click(tabPoint.x, tabPoint.y);
    await delay(500);
  }
}

async function uploadIntoAddMenu(page, filePath, wantedName) {
  const preUpload = await (async () => {
    const deadline = Date.now() + 6000;
    while (Date.now() < deadline) {
      const probe = await page.evaluate(() => {
        const popover = document.querySelector('flow-add-menu-popover-content');
        if (!popover) return null;
        const btn = Array.from(popover.querySelectorAll('button,[role="button"],[role="menuitem"]')).find(el => {
          const r = el.getBoundingClientRect();
          const s = getComputedStyle(el);
          return r.width > 0 && r.height > 0 && s.display !== 'none' && s.visibility !== 'hidden'
            && /Upload media/i.test(el.innerText || el.textContent || '');
        });
        if (!btn) return null;
        const r = btn.getBoundingClientRect();
        return {
          x: r.left + r.width / 2,
          y: r.top + r.height / 2,
          options: popover.querySelectorAll('[role="option"]').length,
        };
      });
      if (probe) return probe;
      await delay(200);
    }
    return null;
  })();
  if (!preUpload) {
    throw new FlowAutomationError('Google Flow did not expose Upload media inside the asset picker.');
  }
  const chooserPromise = page.waitForFileChooser({ timeout: 10000 });
  await delay(120);
  await page.mouse.click(preUpload.x, preUpload.y);
  const chooser = await chooserPromise;
  await chooser.accept([filePath]);

  const deadline = Date.now() + 25000;
  let clickedOption = false;
  while (Date.now() < deadline) {
    await delay(450);
    const st = await page.evaluate((baseOpts, targetName) => {
      const chips = document.querySelectorAll('flow-ingredient-chip').length;
      const popover = document.querySelector('flow-add-menu-popover-content');
      if (!popover) return { chips, popOpen: false, pickPoint: null };
      const opts = Array.from(popover.querySelectorAll('[role="option"]')).filter(el => el.getBoundingClientRect().width > 0);
      const exact = targetName ? opts.find(el => (el.innerText || '').toLowerCase().includes(targetName)) : null;
      const hit = exact || (opts.length > baseOpts ? opts[0] : null);
      if (!hit) return { chips, popOpen: true, pickPoint: null };
      const r = hit.getBoundingClientRect();
      return { chips, popOpen: true, pickPoint: { x: r.left + r.width / 2, y: r.top + r.height / 2 } };
    }, preUpload.options, wantedName);
    if (st.chips > 0) return true;
    if (st.pickPoint && (!clickedOption || st.popOpen)) {
      await page.mouse.click(st.pickPoint.x, st.pickPoint.y);
      clickedOption = true;
      if (await confirmAssetSelection(page, wantedName, 3000)) return true;
      await delay(250);
    }
  }
  return false;
}

async function assetSuggestion(page, referenceAsset, referenceFile = '') {
  currentStage = 'finding the character reference in Flow';
  const lookupInCurrentTab = async name => {
    await searchAssetsInput(page, '');
    if (await findAssetMatchInPopover(page, name, 2500)) return true;
    await searchAssetsInput(page, name);
    return findAssetMatchInPopover(page, name, 2500);
  };

  for (const tabSource of ['\\bAll\\b', '\\bImages\\b']) {
    await selectAssetsTab(page, tabSource);
    if (await lookupInCurrentTab(referenceAsset)) return;
  }

  // Check if the seed image already exists under its filename before uploading another copy.
  const fallbackName = referenceFile ? path.basename(referenceFile) : '';
  if (fallbackName && fallbackName.toLocaleLowerCase() !== referenceAsset.toLocaleLowerCase()) {
    await selectAssetsTab(page, '\\bAll\\b');
    if (await lookupInCurrentTab(fallbackName)) return;
  }

  await selectAssetsTab(page, '\\bAll\\b');
  await searchAssetsInput(page, '');
  if (referenceFile) {
    const fileOk = await fs.access(referenceFile).then(() => true).catch(() => false);
    if (fileOk) {
      currentStage = 'uploading the 2D character sheet to Flow';
      if (await uploadIntoAddMenu(page, referenceFile, fallbackName.toLowerCase())) {
        return;
      }
    }
  }

  const selectPoint = await page.evaluate(() => {
    const select = document.querySelector('flow-add-menu-popover-content mat-select[aria-label="Select project"]');
    if (!select) return null;
    const rect = select.getBoundingClientRect();
    return {
      x: rect.x + rect.width / 2,
      y: rect.y + rect.height / 2,
      current: (select.innerText || '').replace(/\s+/g, ' ').trim(),
    };
  });
  if (selectPoint) {
    await page.mouse.click(selectPoint.x, selectPoint.y);
    await delay(400);
    const projectNames = await page.evaluate(() =>
      Array.from(document.querySelectorAll('.cdk-overlay-pane mat-option,.cdk-overlay-pane [role="option"]'))
        .map(option => (option.innerText || '').replace(/\s+/g, ' ').trim())
        .filter(Boolean),
    );
    let dropdownOpen = true;
    for (const projectName of projectNames) {
      if (projectName === selectPoint.current) continue;
      if (!dropdownOpen) {
        await page.mouse.click(selectPoint.x, selectPoint.y);
        await delay(350);
      }
      dropdownOpen = false;
      const optionPoint = await page.evaluate(name => {
        const option = Array.from(document.querySelectorAll('.cdk-overlay-pane mat-option,.cdk-overlay-pane [role="option"]'))
          .find(candidate => (candidate.innerText || '').replace(/\s+/g, ' ').trim() === name);
        if (!option) return null;
        option.scrollIntoView({ block: 'center', behavior: 'instant' });
        const rect = option.getBoundingClientRect();
        return { x: rect.x + rect.width / 2, y: rect.y + rect.height / 2 };
      }, projectName);
      if (!optionPoint) {
        // Click the select trigger again to close the listbox without dismissing the @ popover.
        await page.mouse.click(selectPoint.x, selectPoint.y);
        await delay(200);
        continue;
      }
      await page.mouse.click(optionPoint.x, optionPoint.y);
      await delay(700);
      if (await findAssetMatchInPopover(page, referenceAsset, 2500)) return;
      await searchAssetsInput(page, referenceAsset);
      if (await findAssetMatchInPopover(page, referenceAsset, 2500)) return;
      await searchAssetsInput(page, '');
    }
    if (dropdownOpen) {
      await page.mouse.click(selectPoint.x, selectPoint.y);
      await delay(200);
    }
  }

  throw new FlowAutomationError(
    'Flow did not offer a unique video asset matching "' + referenceAsset
    + '". Update video_generation.reference_asset with the donut video title shown in Flow.',
  );
}

async function clearPromptBox(page) {
  const clearBtn = await control(page, ['^Clear prompt$'], { required: false, timeoutMs: 600 });
  if (clearBtn) {
    try {
      await clickHandle(page, clearBtn);
      await delay(300);
    } finally {
      await clearBtn.dispose();
    }
  }
  for (const selector of ['button[aria-label="Image ingredient"]', 'button[aria-label="Ingredient"]']) {
    const leftover = await page.$(selector);
    if (leftover) {
      try {
        await clickHandle(page, leftover);
        await delay(250);
      } finally {
        await leftover.dispose();
      }
    }
  }
}

async function focusTextbox(page) {
  const textbox = await visibleElement(
    page,
    ['What do you want to create', 'Describe'],
    '[role="textbox"],textarea,[contenteditable="true"]',
    10000,
  ) || await page.$('[role="textbox"]');
  if (!textbox) {
    throw new FlowAutomationError('Google Flow prompt box was not found.');
  }
  try {
    await clickHandle(page, textbox);
  } finally {
    await textbox.dispose();
  }
}

async function extractFrameAt(ffmpegPath, clipPath, cutSeconds, outPng) {
  currentStage = 'extracting the continuity frame from the previous Flow clip';
  await fs.rm(outPng, { force: true });
  await execFileAsync(ffmpegPath, [
    '-y', '-v', 'error', '-ss', String(cutSeconds), '-i', clipPath, '-frames:v', '1', '-q:v', '2', outPng,
  ]);
  const stat = await fs.stat(outPng).catch(() => null);
  if (!stat || stat.size < 1000) {
    await execFileAsync(ffmpegPath, [
      '-y', '-v', 'error', '-sseof', '-0.3', '-i', clipPath, '-frames:v', '1', '-q:v', '2', outPng,
    ]);
  }
  const finalStat = await fs.stat(outPng).catch(() => null);
  if (!finalStat || finalStat.size < 1000) {
    throw new FlowAutomationError('Could not extract a continuity frame from the previous Flow clip.');
  }
  return outPng;
}

async function attachStartFrame(page, framePngPath) {
  currentStage = 'attaching the continuity frame in Flow Frames mode';
  if (await page.evaluate(() => !!document.querySelector('flow-add-menu-popover-content'))) {
    await page.keyboard.press('Escape');
    await delay(200);
  }
  const clickStartSlot = async () => {
    const startBtn = await control(page, ['^Start$'], { required: false, timeoutMs: 8000 });
    if (!startBtn) {
      throw new FlowAutomationError('Google Flow did not expose the Start frame slot in Frames mode.');
    }
    try {
      await clickHandle(page, startBtn);
    } finally {
      await startBtn.dispose();
    }
  };
  await clickStartSlot();

  // Wait specifically for flow-add-menu-popover-content (never an unrelated tooltip .cdk-overlay-pane).
  let preUpload = null;
  let retriedStart = false;
  const openDeadline = Date.now() + 8000;
  while (Date.now() < openDeadline) {
    await delay(250);
    const probe = await page.evaluate(() => {
      const popover = document.querySelector('flow-add-menu-popover-content');
      const composerImgs = Array.from(document.querySelectorAll('img')).filter(img => {
        const r = img.getBoundingClientRect();
        return r.width > 0 && r.top > window.innerHeight * 0.65 && !img.closest('flow-add-menu-popover-content,.cdk-overlay-pane');
      }).length;
      if (!popover) return { hasPopover: false, found: false, options: 0, composerImgs };
      const options = popover.querySelectorAll('[role="option"]').length;
      const btn = Array.from(popover.querySelectorAll('button,[role="button"],[role="menuitem"]')).find(el => {
        const r = el.getBoundingClientRect();
        const s = getComputedStyle(el);
        return r.width > 0 && r.height > 0 && s.display !== 'none' && s.visibility !== 'hidden'
          && /Upload media/i.test(el.innerText || el.textContent || '');
      });
      if (!btn) return { hasPopover: true, found: false, options, composerImgs };
      const r = btn.getBoundingClientRect();
      return { hasPopover: true, found: true, x: r.left + r.width / 2, y: r.top + r.height / 2, options, composerImgs };
    });
    if (probe.found) {
      preUpload = probe;
      break;
    }
    if (!probe.hasPopover && !retriedStart && openDeadline - Date.now() < 5500) {
      retriedStart = true;
      await clickStartSlot();
    }
  }
  if (!preUpload?.found) {
    throw new FlowAutomationError('Google Flow did not expose Upload media inside the Start frame selector.');
  }

  // Arm Puppeteer file-chooser interception briefly before clicking Upload media so no native OS file sheet blocks Chrome.
  const chooserPromise = page.waitForFileChooser({ timeout: 10000 });
  await delay(120);
  await page.mouse.click(preUpload.x, preUpload.y);
  const chooser = await chooserPromise;
  await chooser.accept([framePngPath]);

  const frameName = path.basename(framePngPath).toLowerCase();
  const deadline = Date.now() + 25000;
  let attached = false;
  while (Date.now() < deadline) {
    await delay(450);
    const state = await page.evaluate((baseImgs, baseOpts, wantedName) => {
      const popover = document.querySelector('flow-add-menu-popover-content');
      const composerImgs = Array.from(document.querySelectorAll('img')).filter(img => {
        const r = img.getBoundingClientRect();
        return r.width > 0 && r.top > window.innerHeight * 0.65 && !img.closest('flow-add-menu-popover-content,.cdk-overlay-pane');
      }).length;
      const startVisible = Array.from(document.querySelectorAll('button,[role="button"]')).some(el => {
        const r = el.getBoundingClientRect();
        if (r.width <= 0 || r.top <= window.innerHeight * 0.65 || el.closest('flow-add-menu-popover-content,.cdk-overlay-pane')) return false;
        const clone = el.cloneNode(true);
        clone.querySelectorAll('mat-icon').forEach(n => n.remove());
        return /^Start$/i.test((clone.textContent || '').replace(/\s+/g, ' ').trim());
      });
      let newOptionPoint = null;
      if (popover) {
        const opts = Array.from(popover.querySelectorAll('[role="option"],button')).filter(el => {
          const r = el.getBoundingClientRect();
          return r.width > 0 && (el.getAttribute('role') === 'option' || wantedName && (el.innerText || '').toLowerCase().includes(wantedName));
        });
        const exact = wantedName ? opts.find(el => (el.innerText || '').toLowerCase().includes(wantedName)) : null;
        if (exact || opts.length > baseOpts) {
          const target = exact || opts[0];
          const r = target.getBoundingClientRect();
          newOptionPoint = { x: r.left + r.width / 2, y: r.top + r.height / 2 };
        }
      }
      return { popoverOpen: !!popover, composerImgs, startReplaced: !startVisible, newOptionPoint };
    }, preUpload.composerImgs, preUpload.options, frameName);

    if (state.composerImgs > preUpload.composerImgs || (state.startReplaced && !state.popoverOpen)) {
      attached = true;
      break;
    }
    if (state.newOptionPoint) {
      await page.mouse.click(state.newOptionPoint.x, state.newOptionPoint.y);
      await delay(350);
      await confirmAssetSelection(page, frameName, 2000).catch(() => false);
    }
  }
  const stillOpen = await page.evaluate(() => !!document.querySelector('flow-add-menu-popover-content'));
  if (stillOpen) {
    await page.keyboard.press('Escape');
    await delay(200);
  }
  if (!attached) {
    throw new FlowAutomationError('Google Flow did not finish attaching the continuity Start frame.');
  }
}

async function setFramesPrompt(page, prompt, framePngPath) {
  await clearPromptBox(page);
  await attachStartFrame(page, framePngPath);
  await focusTextbox(page);
  await clearShortcut(page);
  await page.keyboard.type(prompt, { delay: 2 });
  await delay(300);
}

async function setPrompt(page, prompt, referenceAsset, referenceFile = '') {
  currentStage = referenceAsset
    ? 'entering the Flow prompt and character reference'
    : 'entering the Flow object prompt';
  await clearPromptBox(page);
  await focusTextbox(page);
  await clearShortcut(page);
  if (referenceAsset) {
    await page.keyboard.type('@', { delay: 30 });
    await delay(600);
    await assetSuggestion(page, referenceAsset, referenceFile);

    const chipDeadline = Date.now() + 6000;
    let hasChip = false;
    while (Date.now() < chipDeadline) {
      hasChip = await page.evaluate(() => document.querySelectorAll('flow-ingredient-chip').length > 0);
      if (hasChip) break;
      await delay(200);
    }
    if (!hasChip) {
      throw new FlowAutomationError('Google Flow did not attach the reference video chip to the prompt.');
    }

    const popoverOpen = await page.evaluate(() => !!document.querySelector('flow-add-menu-popover-content'));
    if (popoverOpen) {
      await page.keyboard.press('Escape');
      await delay(200);
    }
    await focusTextbox(page);
    await page.evaluate(() => {
      const textbox = document.querySelector('[role="textbox"]');
      if (!textbox) return;
      const target = textbox.querySelector('p:last-child') || textbox;
      const range = document.createRange();
      range.selectNodeContents(target);
      range.collapse(false);
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
    });
  }
  await page.keyboard.type(prompt, { delay: 2 });
  await delay(300);
}

async function snapshotVideoTiles(page) {
  // Keep row 0 scrolled into view so virtual scrolling does not unload top tiles.
  await page.evaluate(() => {
    const first = document.querySelector('flow-grid-tile-container');
    if (first) first.scrollIntoView({ block: 'start', behavior: 'instant' });
  });
  const loadDeadline = Date.now() + 2500;
  while (Date.now() < loadDeadline) {
    const loaded = await page.evaluate(() => {
      const tiles = Array.from(document.querySelectorAll('flow-grid-tile-container')).slice(0, 6);
      const videoTiles = tiles.map(t => t.querySelector('flow-video-tile')).filter(Boolean);
      return videoTiles.every(vt => {
        const vid = vt.querySelector('video[aria-label="Generated video"],video');
        if (vid && vid.src && !vid.src.startsWith('blob:')) return true;
        const img = vt.querySelector('img[alt="Generated video thumbnail"]');
        return Boolean(img && img.src && img.complete && img.naturalWidth > 0);
      });
    });
    if (loaded) break;
    await delay(200);
  }
  return page.evaluate(() => {
    const tileMediaSrc = tile => {
      const vt = tile.querySelector('flow-video-tile');
      if (!vt) return '';
      const vid = vt.querySelector('video[aria-label="Generated video"],video');
      if (vid && vid.src && !vid.src.startsWith('blob:')) return vid.src;
      const img = vt.querySelector('img[alt="Generated video thumbnail"]');
      return img?.src || '';
    };
    const srcs = [];
    const topVideoSrcs = [];
    const tiles = Array.from(document.querySelectorAll('flow-grid-tile-container'));
    // Track exact DOM nodes and both <video>/<img > sources so top-4 video swaps never match stale clips.
    window.__sfPriorTileSet = new WeakSet(tiles);
    window.__sfPriorTopTile = tiles[0] || null;
    for (const tile of tiles) {
      const src = tileMediaSrc(tile);
      if (src) {
        srcs.push(src);
        if (topVideoSrcs.length < 4) topVideoSrcs.push(src);
      }
    }
    return {
      srcs,
      topVideoSrcs,
      topZeroSrc: tiles[0] ? tileMediaSrc(tiles[0]) : '',
      topZeroAria: (tiles[0]?.getAttribute('aria-label') || '').trim(),
      tileCount: tiles.length,
    };
  });
}

async function waitForNewVideoTile(page, snapshot) {
  currentStage = 'waiting for Flow to generate a clip';
  const priorSrcs = Array.isArray(snapshot) ? snapshot : (snapshot?.srcs || []);
  const anchorVideoSrcs = Array.isArray(snapshot)
    ? priorSrcs.slice(0, 4)
    : (snapshot?.topVideoSrcs || priorSrcs.slice(0, 4));
  const priorCount = Array.isArray(snapshot) ? priorSrcs.length : Number(snapshot?.tileCount || 0);
  const topZeroSrc = Array.isArray(snapshot) ? (priorSrcs[0] || '') : String(snapshot?.topZeroSrc || '');
  const deadline = Date.now() + GENERATION_TIMEOUT_MS;
  let sawNewGeneration = priorCount === 0;
  while (Date.now() < deadline) {
    const state = await page.evaluate((seen, anchors, oldCount, oldZeroSrc) => {
      const seenSet = new Set(seen);
      const anchorSet = new Set(anchors);
      const tileMedia = tile => {
        const vt = tile.querySelector('flow-video-tile');
        if (!vt) return null;
        const vid = vt.querySelector('video[aria-label="Generated video"],video');
        if (vid && vid.src && !vid.src.startsWith('blob:')) {
          return { src: vid.src, ready: true };
        }
        const img = vt.querySelector('img[alt="Generated video thumbnail"]');
        if (img && img.src) {
          return { src: img.src, ready: Boolean(img.complete && img.naturalWidth > 0) };
        }
        return null;
      };
      const alertText = Array.from(
        document.querySelectorAll('[role="alert"],.mat-mdc-snack-bar-container,.error-message'),
      ).map(node => node.innerText || '').join(' ');
      const failed = /not enough credits|out of credits|generation failed|unable to generate/i.test(alertText);
      const tiles = Array.from(document.querySelectorAll('flow-grid-tile-container'));
      if (tiles[0]) {
        tiles[0].scrollIntoView({ block: 'start', behavior: 'instant' });
      }
      const priorSet = window.__sfPriorTileSet;
      const priorTop = window.__sfPriorTopTile;
      const tileZero = tiles[0];
      if (!tileZero) return { failed, started: false, readySrc: null };
      const vtZero = tileZero.querySelector('flow-video-tile');
      const progressZero = Boolean(tileZero.querySelector('[role="progressbar"],mat-progress-bar,mat-spinner'));
      const busyZero = Boolean(vtZero && /\b\d{1,3}%\b|generating|queued|creating|starting/i.test(vtZero.innerText || ''));
      const shiftedDown = Boolean(priorTop && tiles.indexOf(priorTop) >= 1)
        || Boolean(oldZeroSrc && tiles[1] && tileMedia(tiles[1])?.src === oldZeroSrc);
      const countGrew = tiles.length > oldCount;
      const zeroNewAnchor = oldCount > 0 && tiles.indexOf(priorTop) !== 0 && !anchorSet.has(tileMedia(tileZero)?.src || '');
      const started = progressZero || busyZero || countGrew || shiftedDown;

      // Single x1 output always lands at tiles[0]; never fall through to older tiles[1+].
      const more = tileZero.querySelector('button[aria-label="More options"]');
      const media = tileMedia(tileZero);
      const domUntouchedPrior = oldCount > 0 && !countGrew && priorSet && priorSet.has(tileZero) && media?.src === oldZeroSrc;
      const ready = Boolean(
        vtZero && media && media.src && media.ready
        && !seenSet.has(media.src) && media.src !== oldZeroSrc && !domUntouchedPrior
        && more && !progressZero && !busyZero && (started || zeroNewAnchor),
      );
      return {
        failed,
        started: Boolean(started || zeroNewAnchor),
        readySrc: ready ? media.src : null,
      };
    }, priorSrcs, anchorVideoSrcs, priorCount, topZeroSrc);
    if (state.failed) {
      throw new FlowAutomationError('Google Flow reported a credit limit or generation failure; no retry or purchase was made.');
    }
    if (state.started) sawNewGeneration = true;
    if (state.readySrc && sawNewGeneration) return state.readySrc;
    await delay(2500);
  }
  throw new FlowAutomationError('Google Flow generation did not finish within 25 minutes.');
}

async function waitForDownload(downloadDir, before, timeoutMs = 180000) {
  const deadline = Date.now() + timeoutMs;
  const previous = new Map();
  while (Date.now() < deadline) {
    const names = await fs.readdir(downloadDir);
    for (const name of names) {
      if (before.has(name) || /\.(crdownload|download|tmp)$/i.test(name) || name.startsWith('.')) continue;
      const fullPath = path.join(downloadDir, name);
      let stat;
      try {
        stat = await fs.stat(fullPath);
      } catch {
        continue;
      }
      if (!stat.isFile() || stat.size < 10000) continue;
      const priorSize = previous.get(name);
      if (priorSize === stat.size) return fullPath;
      previous.set(name, stat.size);
    }
    await delay(750);
  }
  throw new FlowAutomationError('Google Flow video download did not complete.');
}

async function downloadTileClip(page, tileSrc, destination, downloadDir) {
  currentStage = 'downloading the generated Flow clip';
  const before = new Set(await fs.readdir(downloadDir));
  let lastError = null;
  for (let attempt = 0; attempt < 3; attempt++) {
    try {
      await page.keyboard.press('Escape');
      await delay(200);
      await page.bringToFront();
      const openedMenu = await page.evaluate(src => {
        const tiles = Array.from(document.querySelectorAll('flow-grid-tile-container'));
        const tile = tiles.find(node => {
          const vid = node.querySelector('flow-video-tile video[aria-label="Generated video"],flow-video-tile video');
          const img = node.querySelector('img[alt="Generated video thumbnail"]');
          return vid?.src === src || img?.src === src;
        });
        if (!tile) return false;
        tile.scrollIntoView({ block: 'center', inline: 'center', behavior: 'instant' });
        const more = tile.querySelector('button[aria-label="More options"]');
        if (!more) return false;
        more.click();
        return true;
      }, tileSrc);
      if (!openedMenu) {
        throw new FlowAutomationError('Google Flow did not expose More options on the newly generated clip.');
      }
      await delay(400);
      const dlHandle = await visibleElement(
        page,
        ['\\bDownload\\b'],
        'button,[role="menuitem"],[role="button"]',
        8000,
        '.cdk-overlay-pane',
      );
      if (!dlHandle) {
        throw new FlowAutomationError('Google Flow is missing the Download menu option.');
      }
      const dlPoint = await dlHandle.evaluate(el => {
        const r = el.getBoundingClientRect();
        return { x: r.left + r.width / 2, y: r.top + r.height / 2 };
      });
      await dlHandle.dispose();
      // Move into Download and click it so nested quality submenu opens reliably.
      await page.mouse.move(dlPoint.x, dlPoint.y);
      await delay(150);
      await page.mouse.click(dlPoint.x, dlPoint.y);
      await delay(450);

      const pickedQuality = await clickControl(
        page,
        ['720p.*Original size', '^720p\\b', 'Original size'],
        { required: false, rootSelector: '.cdk-overlay-pane', timeoutMs: 5000 },
      ) || await clickText(
        page,
        ['720p.*Original size', '^720p\\b', '^Download( video)?$'],
        { required: false, rootSelector: '.cdk-overlay-pane', timeoutMs: 3000 },
      );
      if (!pickedQuality) {
        throw new FlowAutomationError('Google Flow did not expose 720p inside the Download submenu.');
      }
      const downloaded = await waitForDownload(downloadDir, before);
      await fs.rm(destination, { force: true });
      await fs.rename(downloaded, destination);
      await page.keyboard.press('Escape');
      await delay(300);
      return;
    } catch (error) {
      lastError = error;
      await page.keyboard.press('Escape').catch(() => { });
      await delay(400);
    }
  }
  throw lastError;
}

async function ensureSilentVideos(page, wantSilent = false) {
  currentStage = wantSilent ? 'enabling silent video mode in Flow settings' : 'enabling native audio in Flow settings';
  const gearPoint = await page.evaluate(() => {
    const btn = document.querySelector('button[aria-label="Settings"]');
    if (!btn) return null;
    const r = btn.getBoundingClientRect();
    const s = getComputedStyle(btn);
    if (r.width <= 0 || r.height <= 0 || s.display === 'none' || s.visibility === 'hidden') return null;
    return { x: r.left + r.width / 2, y: r.top + r.height / 2 };
  });
  if (!gearPoint) return false;
  await page.mouse.click(gearPoint.x, gearPoint.y);

  const deadline = Date.now() + 3000;
  let sw = null;
  while (Date.now() < deadline) {
    await delay(200);
    sw = await page.evaluate(() => {
      const btn = document.querySelector('button[role="switch"][aria-label*="Return silent videos"]');
      if (!btn) return null;
      const r = btn.getBoundingClientRect();
      if (r.width <= 0 || r.height <= 0) return null;
      return { checked: btn.getAttribute('aria-checked') === 'true', x: r.left + r.width / 2, y: r.top + r.height / 2 };
    });
    if (sw) break;
  }
  if (sw && sw.checked !== Boolean(wantSilent)) {
    await page.mouse.click(sw.x, sw.y);
    await page.waitForFunction(expected => {
      const btn = document.querySelector('button[role="switch"][aria-label*="Return silent videos"]');
      return btn && (btn.getAttribute('aria-checked') === 'true') === expected;
    }, { timeout: 2500 }, Boolean(wantSilent)).catch(() => { });
  }
  await page.keyboard.press('Escape');
  await page.waitForFunction(
    () => !document.querySelector('button[role="switch"][aria-label*="Return silent videos"]'),
    { timeout: 2000 },
  ).catch(() => { });
  await delay(200);
  return true;
}

async function generateOne(page, options, destination, downloadDir) {
  const { mode = 'ingredients', modelName = 'Omni 1.2 Flash', referenceAsset, referenceFile = '', framePath = '', projectUrl = '', prompt } = options;
  const preparePrompt = async () => {
    await page.bringToFront();
    await selectVideoModel(page, mode, projectUrl, modelName);
    if (mode === 'frames' && framePath) {
      await setFramesPrompt(page, prompt, framePath);
    } else {
      await setPrompt(page, prompt, referenceAsset, referenceFile);
    }
  };
  await preparePrompt();
  // Verify another Chrome tab did not switch Flow out of Video 8s mode before submitting credits.
  const triggerText = await page.evaluate(() =>
    document.querySelector('[aria-label="Settings trigger"]')?.innerText?.replace(/\s+/g, ' ').trim() || '',
  );
  if (!/\bVideo\b/i.test(triggerText) || !/\b8s\b/i.test(triggerText) || /Nano Banana/i.test(triggerText)) {
    await preparePrompt();
    const rechecked = await page.evaluate(() =>
      document.querySelector('[aria-label="Settings trigger"]')?.innerText?.replace(/\s+/g, ' ').trim() || '',
    );
    if (!/\bVideo\b/i.test(rechecked) || !/\b8s\b/i.test(rechecked) || /Nano Banana/i.test(rechecked)) {
      throw new FlowAutomationError('Google Flow switched away from Video 8s mode ("' + rechecked + '") before generation.');
    }
  }
  const snapshot = await snapshotVideoTiles(page);
  const start = await control(page, ['^Start generation$', '^Generate$']);
  try {
    const enabled = await start.evaluate(element =>
      !element.disabled && element.getAttribute('aria-disabled') !== 'true',
    );
    if (!enabled) {
      throw new FlowAutomationError('Google Flow is not ready to generate; check the selected model, reference, and credits.');
    }
    await clickHandle(page, start);
  } finally {
    await start.dispose();
  }
  const tileSrc = await waitForNewVideoTile(page, snapshot);
  await delay(600);
  await downloadTileClip(page, tileSrc, destination, downloadDir);
  await clearPromptBox(page);
}

async function checkMode() {
  const browser = await connectChrome();
  try {
    const preferred = process.env.FLOW_PROJECT_URL || '';
    if (preferred && preferred.startsWith('https://flow.google.com/project/')) {
      const page = await openOrCreateProject(browser, preferred);
      if (await isFlowPageReady(page, 10000)) {
        process.stdout.write('Google Flow project is ready in signed-in Chrome.\n');
        return;
      }
      throw new FlowAutomationError('The signed-in Google Flow project did not become ready.');
    }
    const candidates = flowTargets(browser, preferred).filter(target => FLOW_PROJECT.test(target.url()));
    for (const target of candidates) {
      const page = await target.page().catch(() => null);
      if (!page) continue;
      await page.bringToFront().catch(() => { });
      if (await waitForPrompt(page, 15000)) {
        process.stdout.write('Google Flow project is ready in signed-in Chrome.\n');
        return;
      }
    }
    throw new FlowAutomationError('No ready signed-in Google Flow project tab was found in Chrome.');
  } finally {
    browser.disconnect();
  }
}

async function renderMode(requestPath) {
  currentStage = 'reading the Flow render request';
  let request;
  try {
    request = JSON.parse(await fs.readFile(requestPath, 'utf8'));
  } catch {
    throw new FlowAutomationError('The local Flow render request could not be read.');
  }
  const groups = request.groups;
  if (!Array.isArray(groups) || !groups.length) {
    throw new FlowAutomationError('Google Flow received an empty scene list.');
  }
  const referenceAsset = String(request.referenceAsset || '').trim();
  const referenceFile = String(request.referenceFile || '').trim();
  const allowTextOnly = Boolean(request.allowTextOnly);
  const work = path.resolve(request.work || '');
  if (!referenceAsset && !allowTextOnly) {
    throw new FlowAutomationError('Set video_generation.reference_asset in config.json.');
  }
  await fs.mkdir(work, { recursive: true });
  const downloadDir = path.join(work, '.flow-downloads');
  await fs.mkdir(downloadDir, { recursive: true });

  const browser = await connectChrome();
  const browserSession = await browser.target().createCDPSession();
  let downloadsEnabled = false;
  try {
    await browserSession.send('Browser.setDownloadBehavior', {
      behavior: 'allow',
      downloadPath: downloadDir,
      eventsEnabled: true,
    });
    downloadsEnabled = true;
    const page = await openOrCreateProject(browser, request.projectUrl || '');
    const projectUrl = page.url();
    const modelName = String(request.model || 'Omni 1.2 Flash').trim();
    const wantSilent = Boolean(request.silentVideos);
    await ensureSilentVideos(page, wantSilent).catch(() => { });
    const ffmpegPath = String(request.ffmpegPath || '').trim();
    const runTag = String(Date.now()).slice(-6);
    const clips = [];
    let prevClipPath = '';
    let prevCutSeconds = 7.4;
    try {
      for (let i = 0; i < groups.length; i++) {
        const group = groups[i];
        if (Number(group.duration) !== 8) {
          throw new FlowAutomationError('The configured Google Flow model requires 8-second reference clips.');
        }
        const destination = path.join(work, 'motion_' + String(i + 1).padStart(2, '0') + '.mp4');
        const requestedMode = String(group.mode || 'ingredients').toLowerCase();
        let framePath = '';
        if (i > 0 && requestedMode === 'frames' && prevClipPath && ffmpegPath) {
          // Unique per-run filename prevents matching stale frame_01.png uploads already in Flow.
          framePath = path.join(work, 'sf_' + runTag + '_f' + String(i) + '.png');
          await extractFrameAt(ffmpegPath, prevClipPath, prevCutSeconds, framePath);
        }
        await generateOne(
          page,
          {
            mode: framePath ? 'frames' : 'ingredients',
            modelName,
            referenceAsset,
            referenceFile,
            framePath,
            projectUrl,
            prompt: String(group.prompt || ''),
          },
          destination,
          downloadDir,
        );
        clips.push({ path: destination, start: Number(group.start), end: Number(group.end) });
        prevClipPath = destination;
        prevCutSeconds = Number(group.cutSeconds) || 7.4;
      }
    } finally {
      await selectVideoModel(page, 'Ingredients', projectUrl, modelName).catch(() => { });
    }
    process.stdout.write(JSON.stringify({ projectUrl, clips }) + '\n');
  } finally {
    if (downloadsEnabled) {
      await browserSession.send('Browser.setDownloadBehavior', { behavior: 'default' }).catch(() => { });
    }
    await browserSession.detach().catch(() => { });
    browser.disconnect();
  }
}

async function main() {
  if (process.argv[2] === '--check') {
    await checkMode();
  } else {
    await renderMode(process.argv[2]);
  }
}

export {
  attachStartFrame,
  checkMode,
  clearPromptBox,
  connectChrome,
  downloadTileClip,
  ensureSilentVideos,
  extractFrameAt,
  openOrCreateProject,
  selectVideoModel,
  setFramesPrompt,
  setPrompt,
  snapshotVideoTiles,
};

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const isCheck = process.argv[2] === '--check';
  let checkGuard;
  const runPromise = isCheck
    ? Promise.race([
      main(),
      new Promise((_, reject) => {
        checkGuard = setTimeout(
          () => reject(new FlowAutomationError('Google Flow browser check timed out while ' + currentStage + '.')),
          65000,
        );
      }),
    ])
    : main();
  runPromise
    .finally(() => clearTimeout(checkGuard))
    .catch(error => {
      if (error instanceof FlowAutomationError) {
        process.stderr.write(error.message + '\n');
      } else {
        const detail = String(error?.message || '').replace(/\s+/g, ' ').trim();
        process.stderr.write(
          'Google Flow browser automation failed while ' + currentStage
          + ' (' + error.constructor.name + (detail ? ': ' + detail : '') + ').\n',
        );
      }
      process.exitCode = 1;
      if (isCheck) process.exit(1);
    });
}
