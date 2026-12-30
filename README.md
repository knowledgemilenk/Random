# safereach

Read-only access to Reddit, X, LinkedIn jobs, GitHub and Bilibili for an AI agent, on Windows.
It has two methods: `direct` (no third-party packages) and `replica` (the Agent-Reach method, with OpenCLI).

## Install

You need Python 3.11 or newer. Do these steps in a terminal, in this folder:

```
python -m safereach setup                      CloakBrowser (default, 562 MB)
python -m safereach setup --browser chrome     or your installed Google Chrome (more secure)
```

Then give the tool a session for each site. Select one method:

```
python -m safereach login x                    opens a window: log in, then close the window
python -m safereach import-session x           type your session keys at a hidden prompt
```

| Site | Session keys for `import-session` |
|---|---|
| `reddit` | `reddit_session` |
| `x` | `auth_token`, `ct0` |
| `linkedin` | `li_at`, `JSESSIONID` |
| `bilibili` | `SESSDATA` (only for subtitles) |

X search needs a login. X sometimes shows profiles, posts and threads without one. GitHub needs no login. Bilibili needs
one only for subtitles.

**Known problem (December 2026):** Reddit refuses `/search.json` with "blocked by network security", also for users who
are logged in. A new login does not help. Both methods use this address. Other Reddit commands can also fail.

`setup`, `login`, `import-session` and `skill` refuse to run without a terminal. This stops an accident, not a hostile agent:
a program can imitate a terminal. Do not give the agent permission to run these commands.

## Use

```
python -m safereach reddit search "python packaging" --limit 5
python -m safereach reddit read https://www.reddit.com/r/python/comments/1abc123/
python -m safereach reddit subreddit python --sort new
python -m safereach x search "from:OpenAI" --limit 5
python -m safereach x profile OpenAI
python -m safereach x posts OpenAI
python -m safereach x thread https://x.com/OpenAI/status/123
python -m safereach linkedin jobs "python developer" --location London
python -m safereach linkedin read https://www.linkedin.com/jobs/view/123/
python -m safereach github search "claude mcp stars:10..300" --limit 10
python -m safereach github read owner/repo              also a link to an issue or pull request
python -m safereach bilibili search "Claude Code" --limit 5
python -m safereach bilibili read https://www.bilibili.com/video/BV1xx411c7mD
python -m safereach bilibili hot --limit 5
python -m safereach bilibili subtitle BV1xx411c7mD
python -m safereach status
python -m safereach logout x
```

Each command prints one JSON object. `--limit` is 1 to 25. Each command reads one page of results.

| `error.code` | What the agent must do |
|---|---|
| `NEED_SETUP`, `NEED_LOGIN` | Ask the user to run the command in the message |
| `RATE_LIMITED`, `BLOCKED` | Stop. The site is paused for one hour. If it is a check for a person, run `login SITE` and do the check |
| `BUSY`, `TIMEOUT` | Try one more time later |
| `SITE_CHANGED` | Tell the user: the tool needs a repair |
| `NOT_FOUND`, `BAD_INPUT` | Correct the input |

### The one-hour pause

After `BLOCKED` or `RATE_LIMITED`, the tool pauses that site for one hour. To ignore the pause, add `--bypass` and a time:

```
python -m safereach x search "python" --bypass 1m       ignore the pause of X for 1 minute
python -m safereach x search "python" --bypass 1h       ignore the pause of X for 1 hour
```

The time is `30s`, `1m`, `1h` and so on, with a maximum of 24 hours. It starts now and applies to all commands for that
site. The 10 seconds between commands stay. `--bypass` removes only the pause of this tool. It cannot remove a block
of the site, and more requests after a block increase the risk for your account.

## Two methods

Both methods have the same commands and use the same login. The switch is one saved setting.

| | `direct` (default) | `replica` |
|---|---|---|
| Path | tool > private pipe > browser > site | tool > OpenCLI > local daemon > extension > browser > site |
| Method of | this project | Agent-Reach 1.6.3, written again here |
| Needs | Python | Python and Node.js 20.18.1 or newer |
| Packages | none | 18 npm packages, fixed hashes |
| GitHub | public API, no account | your `gh` program and its login, then the public API |
| Bilibili | data addresses of the Bilibili page | OpenCLI |
| Result format | fields for each site | `title`, `url`, `author`, `published_at`, `text`, `raw` |

```
python -m safereach setup --replica            install the replica method also
python -m safereach method                     show the method
python -m safereach method replica             switch
python -m safereach method direct              switch back
python -m safereach x profile OpenAI --method replica     one command only
```

`python -m safereach method replica --public-web on` adds the public web fallback of Agent-Reach: if OpenCLI fails for
a technical reason, the tool sends your query to Exa or the post link to Jina. It is off by default.

## Connect to Orca

[Orca](https://github.com/stablyai/orca) runs CLI agents (Claude Code, Codex) in terminals. A skill file tells the
agent how to call this tool. The same skill file serves both methods.

1. In PowerShell: `git clone -b claude/busy-euler-xzojpv https://github.com/knowledgemilenk/Random C:\safereach`
2. `winget install OpenJS.NodeJS.LTS` if you do not have Node.js. Then open a new PowerShell.
3. `cd C:\safereach`, then `python -m safereach setup --replica`. Type `ACCEPT`.
4. `python -m safereach login x`. Log in with a secondary account, wait for the home page, close the window.
   If X refuses the login window, use `python -m safereach import-session x`. In your usual browser, open x.com, then
   F12 > Application > Cookies > `https://x.com`. Copy the values of `auth_token` and `ct0` to the hidden prompts.
   For the other sites, do the same with `login reddit` and `login linkedin`.
5. Test the two methods:
   `python -m safereach x search "python" --limit 3 --method direct`
   `python -m safereach x search "python" --limit 3 --method replica`
6. `python -m safereach skill`. This writes `safereach/SKILL.md` in `.claude/skills` and `.agents/skills`
   in your user folder. Do this step again after an update, or if you move the project folder.
7. In Orca: Settings > Agents > Agent permissions > **Manual**. The Orca default lets agents run commands without
   a question. Also, Settings > Terminal: use PowerShell or Command Prompt, not WSL.
8. Start a **new** Claude Code or Codex session in Orca. Ask: `Use safereach to find 3 X posts about python.`
9. To switch, tell the agent `Switch safereach to replica`, or run
   `python -I "C:/safereach/run.py" method replica` in any Orca terminal. The next command uses it.
10. Approve a command only if it starts with `python -I "C:/safereach/run.py"`, followed by `x`, `reddit`, `linkedin`,
    `github`, `bilibili`, `method` or `status`.

## Audit

```
python -m unittest                          tests
python tools/audit.py                       code, packages, Python, SBOM and the selected browser
python tools/audit.py --browser chrome      the same, for Chrome
python tools/sbom.py                        write sbom.cdx.json again after a code change
```

**The audit fails with CloakBrowser.** Read [SECURITY.md](SECURITY.md) before you use it.
