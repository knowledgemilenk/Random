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

## 3. A plain HTTP client gets a JavaScript challenge, not the page

_Seen 2026-12-30 05:58 UTC_

- `GET https://www.reddit.com/` from `curl` returns `200` with about 8 KB of HTML. It holds an animated logo and a hidden form, and no Reddit content.
- The form submits back to the same address by `GET` with four fields: `solution`, `js_challenge=1`, `jsc_token` and `jsc_orig_r`. An inline script fills in `solution` when the page loads and submits the form.
- The status is `200`, not `403`, so a client that only checks the status code would think it got the home page.
- The page has a strict CSP (`default-src 'none'`), and scripts run only with a per-response nonce.
- It sets one cookie at this point, `edgebucket`, valid for two years on `reddit.com`.
- A real browser passes this step by itself. I did not write anything that solves it outside a browser.
