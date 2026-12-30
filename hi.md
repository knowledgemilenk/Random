# How the Reddit web app is built

Notes from looking at Reddit with [reverse-api-engineer](https://github.com/kalil0321/reverse-api-engineer) 0.20.0.

Each observation is added, committed and pushed as it is found, so this file is a log: later entries can correct earlier ones.

**How this was done:** logged out, from a cloud machine, a small number of page loads. No login, no posting or voting, no bot checks worked around, and no posts, comments or usernames copied into this file. Cookie and token values are left out.

## The structure in short

Written last, from the observations below. Numbers in brackets point to them.

```
    web (Shreddit)       Android app        iOS app
          └───────────────────┼────────────────┘
                              ▼
               Fastly: cache and bot checks
                              │
     ┌───────────────┬────────┴───────┬─────────────────┐
     ▼               ▼                ▼                 ▼
   pages          GraphQL          REST API         app gateway
   www            gql-fed          oauth            devvit-gateway
   Shreddit       federated        r2, the old      apps run in
   server         graph            application       Kubernetes
     └───────────────┴────────┬───────┴─────────────────┘
                              ▼
      separate services: accounts, media, awards, payments …
                              │ events
                              ▼
      Kafka and Redis streams: background work, apps, data feed
```

- **Clients:** the web site, the Android app and the iOS app are three clients of one backend (14).
- **Ways in:** people open pages, clients ask GraphQL, and programs use the REST API with OAuth (10, 11, 12).
- **Data:** every object has a typed id such as `t3_…` for a post, and lists are paged with those ids (7, 8).
- **Front end:** web components built with Lit. The same templates can also be drawn on the server (20).
- **Backend:** r2, the old Python application, still stands behind the REST API. Newer services sit around it (12, 13, 28).
- **Between services:** what happens is published as events, and other services react to them (17, 18, 19).
- **Apps inside posts:** each runs at its own address, on servers that Reddit starts when needed, and gets a fixed set of services (15, 16, 22, 23).

**What this is based on.** Seen live: the DNS records, robots.txt, the two bot checks, and the headers of the few files that loaded (1 to 4, 24, 31, and part of 26). Everything else comes from code and schemas that Reddit publishes for developers. The boxes are named in those sources. How they connect is partly my reading.

**What is missing.** Normal page traffic. Reddit showed the automated browser a CAPTCHA (4), so the calls that the pages make while someone reads or posts were not observed.

**How to fill that gap.** On your own computer with Google Chrome, start `reverse-api-engineer`, choose manual mode, and browse Reddit by hand while it records. The recording contains your own cookies and sign-in tokens, so keep it out of this repository.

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

## 4. An automated browser gets a CAPTCHA on the first page

_Seen 2026-12-30 06:01 UTC_

This is the result of running `reverse-api-engineer agent` against `https://www.reddit.com/` with headless Chromium from a cloud IP address.

- The page is titled "Reddit - Prove your humanity" and asks the visitor to complete a challenge "but not for bots".
- It is Google reCAPTCHA. The widget sits in a form that posts to `/?captcha=1`, and its action name is `edge`.
- The status is again `200`. The response carries `server-timing: reddit-ct;desc="dn=FT,p=IAD,cs=HIT"` and `cache-control: private, no-store`.
- The page has no app code: no custom elements, no Reddit scripts, only the favicon from `www.redditstatic.com/shreddit/`.
- So there are at least two levels of check: the silent JavaScript one that `curl` got (observation 3) and this one, meant for a person.

I stopped there. Solving it, or disguising the browser so that it is not shown, would be getting around a check that says it is there to keep bots out. **Consequence for these notes:** the live pages could not be observed from here, so what follows comes from public sources, and each entry names its source.

## 5. Reddit publishes its own service definitions

_Seen 2026-12-30 06:04 UTC_

Source for the next entries: the npm packages of Devvit, Reddit's developer platform. They are BSD-licensed and maintained by `@reddit.com` accounts, so this is Reddit describing itself. I read version 0.15.9.

- `@devvit/protos` holds the raw Protocol Buffers schemas: 122 services with 554 methods.
- The build settings in it show how they are used: one schema generates Go (gRPC and Connect) and TypeScript (typed clients and Twirp) code. So the platform's backend is Go, and its services talk over gRPC-style calls defined by shared schemas.
- One group of 12 services, `devvit.plugin.redditapi.*`, wraps Reddit's own API. Each method carries the real HTTP method, path and parameters, and a link to the public API documentation.

Limit: this shows what Devvit apps can reach. It is not a full list of what `www.reddit.com` or the mobile apps call.

## 6. The REST API: 151 routes in a few clear families

_Seen 2026-12-30 06:04 UTC_

From `devvit.plugin.redditapi.*` in `@devvit/protos`. Of 197 methods, 151 declare a REST route: 88 `POST`, 49 `GET`, 9 `PUT`, 5 `DELETE`.

**The paths follow the page addresses.** What a person sees at `/r/<name>/hot` a program reads at the same path, with `.json` added:

| What | Route |
|---|---|
| Home feed | `GET /best.json` |
| Subreddit feed | `GET /r/{subreddit}/hot.json`, `/new.json`, `/rising.json`, or `/{sort}.json` with `t` for the period |
| A post with its comments | `GET /comments/{article}.json` |
| More comments of a long thread | `GET /api/morechildren` |
| Several posts by id | `GET /by_id/{post_ids}.json` |
| Same link posted elsewhere | `GET /duplicates/{article}.json` |
| Search in a subreddit | `GET /r/{subreddit}/search.json?q=` |
| Subreddit details | `GET /r/{subreddit}/about`, `/about/rules`, `/about/{where}` |
| User page | `GET /user/{username}/about`, `/user/{username}/{where}` |
| Inbox | `GET /message/{where}.json` |

**Actions are verbs under `/api/`:** `POST /api/save`, `/api/report`, `/api/lock`, `/api/spoiler`, `/api/approve`, `/api/follow_post`. They name the target in the body instead of the path.

**Newer areas look like modern REST,** with resources and `PUT`/`DELETE`: `/api/v1/{subreddit}/removal_reasons/{reason_id}`, `/api/mod/conversations/{conversation_id}`, `/api/mod/notes`, `/r/{subreddit}/api/widget/{id}`.

So three styles from different periods live side by side: page addresses plus `.json`, verb endpoints, and resource endpoints.

## 7. Everything is a "thing" with a typed id

_Seen 2026-12-30 06:04 UTC_

From `thing_type.proto` and `common_msg.proto` in `@devvit/protos`.

Every object has an id made of a type prefix and a short code, such as `t3_abc123`. The prefix numbers match the `ThingType` list:

| Prefix | Object |
|---|---|
| `t1_` | comment |
| `t2_` | account |
| `t3_` | post |
| `t4_` | message |
| `t5_` | subreddit |
| `t6_` | award |

- The REST API wraps each object as `{ "kind": "t3", "data": { ... } }`, so the type is known before the content is read.
- Posts and comments share **one** object, `RedditObject`, with over 100 optional fields. A comment fills `body`, `parent_id` and `link_id`. A post fills `title`, `selftext` and `url`.
- A comment points to its post (`link_id`, always `t3_`) and to what it answers (`parent_id`, `t1_` or `t3_`). Those two fields are enough to rebuild the tree.
- Text comes twice, as Markdown (`body`) and as ready-made HTML (`body_html`).
- `subreddit_type` includes the value `user`: a user's profile is handled as a kind of subreddit.

## 8. Paging uses object ids as cursors, not page numbers

_Seen 2026-12-30 06:04 UTC_

From the `Listing` message and the route templates in `@devvit/protos`.

- Lists come in one envelope: `{ "kind": "Listing", "data": { "after", "before", "children", "dist" } }`. `children` holds the items and `dist` counts them.
- To get the next page, send the `after` value back as a parameter. `before` goes the other way.
- The list routes share the same five parameters: `after`, `before`, `count`, `limit`, `show`. 22 of the 49 `GET` routes take both `after` and `before`, but one request may use only one of them.
- A page of posts holds 25 items by default and 100 at most. The moderation log allows 500, and the flair list 1,000.
- This suits a feed that changes all the time: a page number would shift when new posts arrive, a cursor does not.
- Comments page differently. A long thread comes back with "more" entries, which hold only a `count` and a list of child ids. The client asks for those with `GET /api/morechildren`, giving the ids and the post's `link_id`.

## 9. Media is served from separate hosts

_Seen 2026-12-30 06:04 UTC_

From field comments and examples in `@devvit/protos`.

| Host | What it serves |
|---|---|
| `i.redd.it` | original images |
| `preview.redd.it` | avatars in the examples; the name suggests resized previews too |
| `v.redd.it` | video |
| `styles.redditmedia.com` | subreddit icons and banners, under `/t5_<id>/styles/` |

- Each video is offered three ways: an MPEG-DASH playlist (`DASHPlaylist.mpd`), an HLS playlist (`HLSPlaylist.m3u8`) and a plain MP4 as a fallback (`DASH_1080.mp4?source=fallback`).
- A separate low-quality file (`DASH_96.mp4`) feeds the preview shown while dragging the progress bar.
- Each video has a `transcoding_status`, so uploads are converted in the background.
- "GIFs" are stored as video, marked with `is_gif`.
- Widget images are uploaded with a "lease". The client asks `POST /r/{subreddit}/api/widget_image_upload_s3`, gets the form fields for a direct upload to Amazon S3 plus a WebSocket address, and sends the file to S3 itself. So the file does not pass through Reddit's application servers.

## 10. GraphQL: one address, named queries, no query text sent

_Seen 2026-12-30 06:05 UTC_

From the code of `@devvit/cli` (`lib/http/gql.js`) and `@devvit/reddit`.

- Reddit's own command line tool sends GraphQL as `POST https://gql-fed.reddit.com`, signed with an OAuth bearer token.
- The body has three parts: `operationName`, `variables`, and `extensions.persistedQuery` with `version: 1` and a `sha256Hash`. This is the "persisted query" pattern: the server already holds the query, and the client sends only its fingerprint. An outsider watching the traffic sees which query ran, but not its text.
- "fed" stands for federation: a code comment points to a "fed migration guide". A federated graph is one GraphQL address in front of several services that each own part of the data. An older address, `gql.reddit.com`, appears only in a comment next to deprecated types.
- Each client registers its own version of a query: `GetSubredditInfoById` has a different hash in the command line tool and in the app library.

Operations named in the code:

| Kind | Operations |
|---|---|
| Read | `Identity`, `GetSubredditInfoById`, `GetSubredditInfoByName`, `GetSubredditLeaderboard`, `GetSubredditStyles`, `GetUserSocialLinks`, `GetThumbnailV2`, `GetDevvitPostData`, `GetVaultContactByAddress`, `GetVaultContactByUserId` |
| Change | `CreateShareUrl`, `SetSuggestedSort` |

- Reads start from fields such as `subredditInfoById`, `postInfoById`, `user.profile` and `vault.contact`, with the same `t5_` and `t3_` ids as the REST API.
- Changes take a single `input` object and answer with `ok` plus the result.

## 11. Sign-in for programs is standard OAuth 2, and calls then move to another host

_Seen 2026-12-30 06:05 UTC_

From `@devvit/cli` (`util/auth.js`, `lib/http/oauth.js`, `lib/auth/`).

1. The person approves access at `https://www.reddit.com/api/v1/authorize`, with `response_type=code`, `client_id`, `redirect_uri`, `scope`, `state` and `duration`.
2. The program swaps the code for tokens at `POST https://www.reddit.com/api/v1/access_token`. It identifies itself with HTTP Basic: the client id, and an empty secret for an installed app.
3. The answer holds `access_token`, `refresh_token`, `expires_in`, `scope` and `token_type: bearer`. `duration=permanent` is what this tool sends to get a lasting sign-in.
4. The same address renews the access token (`grant_type=refresh_token`), and `POST /api/v1/revoke_token` ends it.
5. API calls then go to **`https://oauth.reddit.com`**, not `www`, with `Authorization: Bearer <token>`. Example: `GET /api/v1/me.json`.

The same bearer token also works for GraphQL. So `www` handles people and sign-in, `oauth` handles REST calls from programs, and `gql-fed` handles GraphQL.

## 12. www.reddit.com is one address with at least two applications behind it

_Seen 2026-12-30 06:06 UTC_

From the settings of `@devvit/cli` (`lib/config.js`), which list each production address next to its internal test copy.

- For normal use, the site and the sign-in endpoints are both `https://www.reddit.com`. In Reddit's test setup they are two separate services: `reddit` for `/api/v1` sign-in, and `reddit-service-shreddit` for the pages people open.
- So the web front end is its own application, called **Shreddit**. That matches the asset folder seen live: the CAPTCHA page loads its icon from `www.redditstatic.com/shreddit/`.
- The older application is called **r2**. Code comments call the REST API "the r2 API" and describe its quirks as "R2 bug", and the sign-in functions are named `fetchR2OAuthGrant` and `fetchR2OAuthRefresh`.
- GraphQL is a third service, `reddit-service-graphql`.

Reading: requests to `www.reddit.com` are routed by path, either to Shreddit for pages or to r2 for `/api/...`. The routing itself is an inference from these settings. I could not watch it happen.

## 13. The backend is an old monolith surrounded by separate services

_Seen 2026-12-30 06:06 UTC_

From source comments in `@devvit/protos` that say where a definition was copied from.

| Service | Role, as far as the comments show |
|---|---|
| `r2` | the original Python application. Its API controller is one file with more than 8,500 lines |
| `reddit-service-graphql` | the GraphQL service. The code referenced is Python |
| `reddit-service-award` | awards. The code referenced is Python |
| `reddit-service-pay-api` | payments, defined in Protocol Buffers |
| `account-api`, `media-api` | accounts and media, defined in Protocol Buffers |
| `data-api-firehose` | a stream of Reddit data for organizations that subscribe to it |
| `devplatform-api` | the developer platform |

- The older pieces referenced are Python, and the newer ones are defined by Protocol Buffers schemas. The developer platform generates Go from them.
- Shared tools named in comments: **Decider** picks which variant of an experiment a user gets, and **dynconfig** changes settings while services are running.

Limit: this lists only the services that the developer platform happens to mention. The real number is certainly higher.

## 14. Three official clients, one of them the web

_Seen 2026-12-30 06:06 UTC_

From `context.proto` in `@devvit/protos`.

- The list of clients that can show an app is short: `ANDROID`, `IOS` and `SHREDDIT`. So the web site is treated as a client of the same backend, next to the two mobile apps.
- Mobile versions are written as year, release number in that year, attempt and build number, such as 2025, release 1. The web client has a normal `major.minor.patch` version instead.
- All three receive app posts and promoted posts through GraphQL. The app data of a post is passed through as an opaque block, so that, in the words of the schema, the backend and web view code can "update without client changes".
- Older structures are kept and marked `deprecated` instead of removed, probably because old versions of the mobile apps stay in use.

## 15. Interactive posts are small web pages in a frame, with a signed pass

_Seen 2026-12-30 06:06 UTC_

From `context.proto`, `surface.proto`, `post.proto` and `request_context.proto` in `@devvit/protos`.

- An interactive post, such as a game, is a web page shown inside the post. It lives on its own domain, not on `reddit.com`: `https://{app}-{location}-{version}-webview.devvit.net/`. The separate domain keeps app code away from Reddit's cookies.
- The page is opened with a signed token (a JWT) in the address. The token holds the app and its version, the post, the subreddit and the user. The app's server trusts the token, so the page cannot claim to be someone else.
- For actions such as "show a form" or "open this link", the page sends a message to the client around it, called an **effect**, and the client does it.
- Effects defined so far include showing a form or a message, going to an address, creating an order, subscribing to live updates, sharing, and entering full screen.
- An app needs the user's agreement to act in their name. There are three permissions: submit a post, submit a comment, and subscribe to a subreddit.

## 16. App code runs in Kubernetes pods, on Google Cloud and AWS

_Seen 2026-12-30 06:06 UTC_

From `orchestrator.proto`, `autoscaler.proto`, `standby.proto` and `compute_cluster.proto` in `@devvit/protos`.

| Part | Job |
|---|---|
| Gateway (`devvit-gateway.reddit.com`) | receives calls for apps and passes them on |
| Orchestrator | prepares an app version for one installation, and removes it |
| Runtime, called Elysium | runs the app's code |
| Autoscaler | the only part allowed to change how many copies run |

- The runtime exists in production, canary and staging versions, on Google Cloud (GKE is named) and on AWS. An earlier Go-based runtime is marked deprecated.
- An app can have no running copy at all. When one is needed, the autoscaler is asked to bring it back to at least one ("ensure pod exists").
- "Standby" pods wait without an app and load one when it is needed, presumably to make starts faster.
- App files are stored on S3 or Google Cloud Storage, and static files are served through a CDN.

## 17. Every action is an event named by source, action and noun

_Seen 2026-12-30 06:08 UTC_

From `events.proto` and `options.proto`, stored in the compiled schema set of `@devvit/protos`.

Reddit names what happens with three words: who did it, what they did, and to what.

| Event an app receives | Source | Action | Noun |
|---|---|---|---|
| Post submitted | `backend` | `submit` | `post` |
| Post created | `firehose` | `create` | `post` |
| Post edited | `backend` | `edit` | `post` |
| Post flair changed | `backend` | `apply_flair` | `post` |
| Comment submitted | `backend` | `submit` | `comment` |
| Comment reported | `backend` | `report` | `comment` |
| Post held back by AutoModerator | `automoderator` | `filter` | `post` |
| Post approved | `moderator` or `admin` | `approve` or `unremove` | `post` |
| Someone joins a subreddit | `backend` | `subscribe` | `subreddit` |
| Account deleted | `backend` | `deactivate` | `user` |

- One event for an app can come from several real ones. "Post deleted" covers `delete` by the author and `remove`, `takedown` and `purge` by Reddit staff.
- A deletion carries who did it (`USER`, `ADMIN`, `MODERATOR`) and a reason such as `SPAM` or `LEGAL`.
- "Submitted" and "created" are two separate events for the same post. The library says that "created" comes "after safety delay". So a new post is first checked, and only then announced as created.
- The same events go to two places: the gateway for apps, and the firehose for data customers.

## 18. Background work runs on Kafka, through a framework called Cloudroutines

_Seen 2026-12-30 06:08 UTC_

From the `reddit.coreplatform.cloudroutines` schemas in the compiled set of `@devvit/protos`.

- A service publishes an event to a topic. Cloudroutines then calls a function that another service has registered for it. So services react to each other's events without calling each other directly.
- The topics are Kafka topics: positions in them are given as Kafka partitions and offsets.
- Each function chooses its order: strictly in sequence, any order for speed, or in sequence per key. The last one keeps, for example, the events of one post in order while different posts run at the same time.
- When a function fails, it can try again later, block, skip the event, or set it aside in a "dead letter queue".
- Past events can be replayed for a chosen time window, which allows a repair after a faulty release.
- Events use the open CloudEvents format as their envelope.
- Work can also be scheduled for later, and an operation's state can be followed from pending to completed.

## 19. A data feed under contract exists next to the public API

_Seen 2026-12-30 06:08 UTC_

From the `DataApiAdmin` service, `options.proto`, `filter.proto` and the research schemas in `@devvit/protos`.

- Organizations can hold a **subscription** to a stream of Reddit data, called the firehose. An organization's record holds the end date of its contract, its subscriptions, and its access tokens, which expire and can be revoked.
- A subscription chooses the event types, the subreddits, and one of three data tiers. The first tier gives the least data and the third the most.
- Event types: posts created, edited, deleted and approved; the same for comments; votes; moderator actions; account deletions.
- Each event type is also the name of a Redis stream, so Redis carries the feed.
- Deletions are part of the feed, presumably so that a customer can remove content that people deleted.
- Researchers have their own records, separate from commercial organizations.
- Items carry safety information for filtering: approval state, sexually explicit content, an abuse score for comments, and scores named "Perspective".

## 20. The web front end is built from web components, and the same template is drawn in two places

_Seen 2026-12-30 06:12 UTC_

From `@devvit/ui-renderer` 0.13.9, the part of the web client that draws app posts. Reddit publishes it on npm.

- Each piece of the page is a custom HTML element, written with the open library **Lit** and styled with Tailwind.
- The first part of an element's name tells which layer it belongs to:

| Name starts with | What it is | Examples |
|---|---|---|
| `faceplate-` | basic building blocks | form, text input, switch, carousel, progress |
| `rpl-` | design system pieces | dialog, modal card |
| `shreddit-` | the web application itself | video player |
| `devvit-` | app posts | custom post, form dialog, web view |

- The same template can be drawn on the server and in the browser. On the server, Reddit's own library (`@reddit/baseplate/html`) turns it into HTML. For the browser, the build swaps that library for Lit. A comment in the build script explains this: the Reddit library is "a server-side only library and should not be used in the browser".
- Elements do not call each other. They send an event up the page, and whatever surrounds them reacts. For example, `faceplate-alert` asks the page to show a short message.
- An app post that scrolls out of view is paused. What it wanted to do waits until it is visible again.
- The `@reddit/faceplate`, `@reddit/rpl-web` and `@reddit/baseplate` packages are named as dependencies but are not on public npm, so their code could not be read.

Limit: this package only covers app posts. That the whole site is built this way is not shown here. It does fit a [public comment from August 2024](https://news.ycombinator.com/item?id=41216242), which describes the newest Reddit site as "not the React version, but the Lit version that's replacing it".

## 21. Live updates reach a post through the page around it

_Seen 2026-12-30 06:12 UTC_

From `realtime.proto` and `event.proto` in `@devvit/protos`, and the code of `@devvit/realtime`.

- The `Realtime` service has two calls: `Send` puts a message on a named channel, and `Subscribe` opens a stream for a list of channels.
- An app sends from its own server. The app's page only listens.
- The page does not open a connection itself. It gives the client around it the full list of channels it wants, each time that list changes. The client then subscribes or unsubscribes.
- Messages come back to the page as ordinary browser `message` events of type `devvit-message`. There are three kinds: subscribed, unsubscribed, and data.
- A comment in the schema says the client receives these messages "on a websocket connection".
- The client adds a prefix to each channel name, and the library removes it again. Presumably this keeps two apps with the same channel name apart.
- Uploads use a WebSocket too (observation 9), presumably to report when the image is ready.

Not seen: the address of the live connection. It is not in any of the published packages.

## 22. The older kind of app post runs in the browser first, and on the server only when it must

_Seen 2026-12-30 06:13 UTC_

From the README of `@devvit/runtime-lite` 0.13.9 and the code of `@devvit/ui-renderer` 0.13.9.

There are two kinds of interactive posts. The newer kind is a web page in a frame (observation 15). The older kind, which the schemas call "Devvit Classic", describes its layout as blocks, and the client draws them.

For the older kind, the same app code can run in two places: on the reader's device, or on Reddit's servers.

1. The server draws the post the first time, because that is faster than waiting for the app to download.
2. The app downloads in the background.
3. From then on, each action runs on the device first.
4. On the device the app cannot use the network, the Reddit API or storage. If it tries, the run stops with an error called `CircuitBreak`, and the same request is run again on the server.

On the web, the app is closed in by several layers:

```
the post
└─ devvit-custom-post           an element on the page
   └─ web worker                a separate thread
      └─ QuickJS                a small JavaScript engine inside the browser's own
         └─ the app's code
```

- The Android and iOS apps use the same runtime but without the QuickJS layer. The README says app code and runtime are both treated as untrusted there.
- Calls to the server use gRPC-web. They go to the gateway with the user's cookies, and only nine named headers are allowed through.
- This older kind is being retired: 11 of its 13 event types are marked deprecated in the current schema (0.15.9).
- The README names two web clients that load this runtime: `shreddit` and `d2x`. The second is presumably the earlier, React-based site.

## 23. What Reddit gives an app, and what it checks

_Seen 2026-12-30 06:14 UTC_

From the `devvit.plugin` schemas in `@devvit/protos`. An app gets what it needs from Reddit through a set of services.

| Service | What the app gets |
|---|---|
| Redis | 42 commands. Keys are kept apart for each installation, unless the app asks for the area shared by all its installations. Each installation has a quota in MB. |
| Scheduler | Run something once at a set time, or on a cron schedule. |
| HTTP | Calls to outside addresses. The domain must be approved first: a request is pending, approved or denied, and has a named reviewer. |
| External endpoints | An address on `devvit.net` that outside systems can call with a token. Tokens are either single-use and short-lived, or managed by the developer. |
| Media | Give it a file's address, and it returns a Reddit media id and address. |
| Payments | Products and orders. Prices are in gold, Reddit's own currency, which is the only one in the schema. |
| Notifications | Push messages and a badge for games. People can opt in and out. |
| Language models | Write text, or answer set questions about a text (yes or no, one of several, a score) with probabilities. The examples name models from Google and OpenAI. |
| Reddit API | 197 methods, called as the app or, with permission, as the user. |

**Checks on Reddit API calls.** Of the 151 methods that lead to a REST route:

- 70 require that the subreddit in the call is the one where the app is installed.
- 25 more require that the post or comment belongs to that subreddit.
- 15 of these 95 only write a warning by default. A central switch can turn on refusal for chosen apps.
- The other 56 have no such rule in the schema. Most of them read data, or handle moderator mail and private messages. The schema does not say what else the server checks.

## 24. Static files sit in Amazon S3, behind Fastly, and are cached practically forever

_Seen 2026-12-30 06:15 UTC_

Seen live, in the response headers that `reverse-api-engineer` recorded for `https://www.redditstatic.com/shreddit/assets/favicon/64x64.png`. This was the only Reddit file the CAPTCHA page loaded.

- `x-amz-server-side-encryption: AES256` is a header that Amazon S3 adds, so the file is stored there.
- `via: 1.1 varnish` and `server: snooserv` show that it is served through Fastly, like the pages (observation 1).
- `cache-control: max-age=2147483648, immutable` tells the browser to keep it for 68 years without asking again. So a changed file needs a new address.
- `alt-svc: h3` offers HTTP/3. The page itself did not offer it.
- `timing-allow-origin` lists only `www.reddit.com` and `reddit.com`, which lets Reddit's own pages measure how fast these files load.
- The page is the opposite: `cache-control: private, no-store`, so it is never kept.

## 25. Some client logic is written once in Kotlin and compiled for the web

_Seen 2026-12-30 06:15 UTC_

From `@devvit/multiplatform` (published 14 August 2025) and `webDispatcher.js` in `@devvit/ui-renderer`.

- The package is Kotlin code compiled to JavaScript. The comments call it "KMP", short for Kotlin Multiplatform.
- It holds the **dispatcher** for the older kind of app post: the part that queues events, keeps the app's state and timers, and decides whether the device or the server runs the next step (observation 22).
- The web client puts a thin adapter of its own around it. A comment there talks about waiting for "consensus across platforms", so presumably the mobile apps use the same Kotlin source.
- The web package also still has the same logic in TypeScript. `devvit-surface` uses the Kotlin version and `devvit-custom-post` the TypeScript one. Which of them Reddit's site uses today is not visible here.

## 26. App pages report clicks, speed and errors, and this informs feed ranking

_Seen 2026-12-30 06:16 UTC_

From `@devvit/web-view-scripts` 0.15.9, `telemetry.proto`, and the response headers that the tool recorded.

**App pages**

- When an app is uploaded, Reddit adds its own script to every page of it: `https://webview.devvit.net/scripts/devvit.v1.min.js`. The script is not part of the app, so Reddit can change it at any time.
- It reports each click, when the page has loaded, and speed figures: time to first byte, first and largest paint, and time until usable.
- The page passes these to the client around it, and the client sends them on.
- A code comment says what they are for: "to inform app performance and feed ranking". So how an app behaves may affect where its posts appear.
- An app can also report a "journey", such as one game with its progress and score. Reddit accepts these only from apps on an allow list. It drops duplicates and anything above a rate limit.
- Errors go to `error-tracking.reddit.com` in Sentry's format. Only the first error on a page counts, and only 1 in 100 is sent, without cookies.

**All pages**

- The home page response asks the browser itself to report on its network requests to Reddit (Network Error Logging). It asks for all of them, successful or not, and for static files 2%.
- Those reports go to `w3-reporting-nel.reddit.com`. A second address, `w3-reporting-csp.reddit.com`, collects cases where the browser blocked something under the page's security rules.

## 27. Experiments decide who sees what, and being counted is a separate step

_Seen 2026-12-30 06:16 UTC_

From `experiments.proto`, `feature.proto`, `context.proto` and `user.proto` in `@devvit/protos`.

- A system called **Decider** gives a user one variant of an experiment, looked up by the experiment's name.
- Getting a variant and being counted are two steps. One call can do both, but does not by default. The second step is called *exposure*. The schema says to record it "where experiment behavior diverges, including for control users". So people who never reach the changed part need not be counted.
- If Decider does not answer, the app gets no variant and carries on. A broken experiment does not break the page.
- Variants also reach app pages with the post itself: its GraphQL data holds a list of experiment names and variants. One real name in the code is `devvit_require_trusted_events`.
- Only Reddit's own apps may use the experiments service.
- The REST API has an older form of the same idea. The account record has a `features` field with 37 entries. Most are on/off switches, such as `chat` and `live_comments`, and three are experiments with an id, an owner and a variant.
- 7 of the 37 have `mweb` and `xpromo` in their name, presumably the prompts on the mobile site to open the app.

## 28. Reddit's Python services share one framework, Baseplate

_Seen 2026-12-30 06:16 UTC_

From `baseplate` 2.7.1 on PyPI (13 November 2024), which describes itself as "reddit's python service framework".

- The idea, from its README: many services are easier to manage "when they all have the same shape".
- A service is one of three kinds: an HTTP server (Pyramid), a Thrift server, or a worker that reads a queue (Kafka or AMQP).
- Small helper programs, called sidecars, run next to a service. The service only touches a local file or a local queue, and the helper talks to the central system:

| Helper | On the service's machine | Central system |
|---|---|---|
| live data watcher | a settings file, read again when it changes | ZooKeeper |
| secrets fetcher | a file with keys and passwords | Vault |
| event publisher | a queue of events | the event collector |
| trace publisher | a queue of traces | Zipkin |

- Services find each other through a proxy on their own machine: HAProxy, set up by Synapse. A service connects to `localhost`, and the proxy picks a server.
- Each internal call carries the trace ids and an "edge context", presumably what is known about the original request, such as who sent it. Thrift calls also carry the time that is left to answer (`Deadline-Budget`).
- These headers are not trusted by default. The code warns to trust them only in services that the public cannot reach.
- The ready-made clients show what the services work with: Cassandra, Memcached, Redis, SQL databases, Kafka, Thrift and HTTP.
- The event publisher packs "V2" batches, and the schema for app pages says that the client sends its figures as "v2 events" (observation 26). So events from browsers and from backend services probably end up in the same collector.

Limit: this is the last version on PyPI. Reddit may use a newer one inside. The web front end depends on a JavaScript package of the same name, `@reddit/baseplate`, which is not public (observation 20).

## 29. Making a post: one call with a kind, and an app can bring its own editor

_Seen 2026-12-30 06:17 UTC_

From `linksandcomments_msg.proto` and `create_post.proto` in `@devvit/protos`.

**The normal way**

- One call, `Submit`, creates every ordinary post. A field called `kind` says which sort: `self` (text), `link`, `image`, `video`, `videogif` or `crosspost`. App posts have a second call, `SubmitCustomPost`, with the same fields.
- Media is uploaded first. The post then gives the address that the upload returned. A video also needs the address of a thumbnail.
- The text comes either as Markdown or as rich text (a JSON document), not both.
- An app post can also carry a rich-text version, as a fallback.
- The answer holds the id and address of the new post.

**With an app's editor**

The client keeps the fields that every post has: title, community, flair, NSFW and spoiler. The app looks after its own content, and the two talk through messages:

1. The app's editor says that it has loaded.
2. It says whenever the draft becomes ready to post, or stops being ready.
3. When the person posts, the client sends `SubmitPost` with the shared fields and a request id.
4. The app creates the post and answers with the same request id, plus the new post's id or an error code.

The error codes admit when the outcome is unknown. For a timeout or a network error, the schema says that a post may still have been created. So a client should check before it tries again.

## 30. Ads arrive as posts, and app posts can be ads too

_Seen 2026-12-30 06:17 UTC_

From `context.proto`, `ads.proto`, `app_info.proto` and `promoted_telemetry.proto` in `@devvit/protos`, and the code of `@devvit/ads`.

- In GraphQL an ad has its own type, `AdPost`. When the ad is an app post, the client (web, iOS or Android) copies the ad's data from that answer into the app's page while drawing it. The limit is 2 KB.
- The example in the schema is a click address, `https://alb…`, presumably the place that counts clicks on ads.
- Each app has a mark that says whether it is used as an ad. Once such an app has been reviewed and published, the mark stays for good unless a Reddit admin changes it.
- An app inside an ad can report set steps: `start`, `select`, `complete`, `fail`, `retry`, `showResult`, `cta`, and three free ones. The limit is 50 a minute.
- Advertisers see the counts in Reddit Ads Manager at `ads.reddit.com`.
- Each subreddit's record has a field called `advertiser_category`.

## 31. Which address does what, and who carries it

_Seen 2026-12-30 06:18 UTC_

The addresses and their jobs come from the earlier observations. The last column comes from public DNS, looked up through `dns.google`.

| Address | Job | Carried by |
|---|---|---|
| `www.reddit.com` | pages and sign-in | Fastly |
| `oauth.reddit.com` | REST API for signed-in programs | Fastly |
| `gql-fed.reddit.com` | GraphQL | Fastly |
| `devvit-gateway.reddit.com` | calls from app posts to the apps' servers | Fastly |
| `{app}-…-webview.devvit.net` | the pages of app posts | Fastly |
| `{app}-…-external.devvit.net` | calls from outside systems to an app | Fastly |
| `webview.devvit.net` | the script Reddit adds to app pages | Fastly |
| `i.redd.it`, `preview.redd.it`, `v.redd.it`, `styles.redditmedia.com` | images, video, icons and banners | Fastly |
| `www.redditstatic.com` | the site's own static files | Fastly |
| `error-tracking.reddit.com` | errors from app pages | Fastly |
| `developers.reddit.com` | portal for app developers | Fastly |
| `ads.reddit.com` | tools for advertisers | Fastly |
| `w3-reporting.reddit.com`, `w3-reporting-nel…`, `w3-reporting-csp…` | reports that browsers send | **Cloudflare** |

- The browser reports are the only exception. It is probably on purpose: a report about trouble at Fastly has to arrive while Fastly is in trouble.
- `devvit.net` has a wildcard record, like `reddit.com`. So each app version can have its own address without a new DNS record.
- `alb.reddit.com` has a record of its own that differs from the wildcard, so somebody set it up. It is probably the click address `https://alb…` from observation 30.
