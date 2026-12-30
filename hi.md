# How the Reddit web app is built

Notes from looking at Reddit with [reverse-api-engineer](https://github.com/kalil0321/reverse-api-engineer) 0.20.0.

Each observation is added, committed and pushed as it is found, so this file is a log: later entries can correct earlier ones.

**How this was done:** logged out, from a cloud machine, a small number of page loads. No login, no posting or voting, no bot checks worked around, and no posts, comments or usernames copied into this file. Cookie and token values are left out.

## 1. Everything public sits behind Fastly

_Seen 2026-12-30 05:58 UTC_

- `www.reddit.com`, `old.reddit.com`, `oauth.reddit.com` and the media hosts all point at `reddit.map.fastly.net` in public DNS. Media and static hosts use the `dualstack.` variant.
- Responses agree: `via: 1.1 varnish` (Fastly runs on Varnish), and Reddit relabels its server as `server: snooserv`.
- One exception seen: `w3-reporting.reddit.com`, where browsers send network-error and CSP reports, points at Cloudflare.
- `*.reddit.com` is a wildcard record. A made-up name also resolves to Fastly, so a `reddit.com` subdomain resolving does **not** prove that the service exists. The other domains (`redd.it`, `redditstatic.com`, `redditmedia.com`, `redditspace.com`) have no wildcard.

## 2. robots.txt disallows everything

_Seen 2026-12-30 05:58 UTC_

`https://www.reddit.com/robots.txt` is two rules long:

```
User-agent: *
Disallow: /
```

Its comments point to Reddit's Public Content Policy. The file is dated 1 July 2024 (`last-modified`). So automated crawling of the site is not welcome, and the approved way to read Reddit from a program is its official Data API with a registered app. These notes describe how the site is built. They are not a basis for a scraper.
