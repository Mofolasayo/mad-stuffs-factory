# Privacy Policy — Object Confessions Factory

**Effective date: 3 December 2026**

Object Confessions Factory is a personal automation tool used by the channel owner to generate and publish original 8-second animated comedy Shorts and weekly 16:9 compilations to their YouTube channel.

## Data accessed
When authorized via Google OAuth, the tool uses permissions strictly to read the channel name, upload videos/metadata (`youtube.upload`, `youtube.readonly`), and optionally update video visibility (`youtube.force-ssl`). It never accesses viewer data, comments, analytics, or private personal emails.

## Storage & Third Parties
OAuth credentials are stored solely in the channel owner's private GitHub Actions repository secrets. A small local state file (`state/posted.json`) tracks posted video IDs and titles to avoid duplicate uploads. Video generation prompts run through the owner's signed-in Chrome Google Flow session.
