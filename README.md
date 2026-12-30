# safereach

Read-only access to Reddit, X and LinkedIn jobs for an AI agent, on Windows.
It uses Python with no third-party packages, and one browser that it controls through a private pipe.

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

X search needs a login. X sometimes shows profiles, posts and threads without one.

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

## Connect to X, then to Orca

[Orca](https://github.com/stablyai/orca) runs CLI agents (Claude Code, Codex) in terminals. The agent gets a skill
file that tells it how to call this tool.

1. In a Windows terminal: `git clone -b claude/busy-euler-xzojpv https://github.com/knowledgemilenk/Random C:\safereach`
2. `cd C:\safereach`, then `python -m safereach setup`. Type `ACCEPT`.
3. `python -m safereach login x`. Log in with a secondary account, wait for the home page, close the window.
   If X refuses the login window, use `python -m safereach import-session x`. In your usual browser, open x.com, then
   F12 > Application > Cookies > `https://x.com`. Copy the values of `auth_token` and `ct0` to the hidden prompts.
4. Test: `python -m safereach x search "python" --limit 3`. The result must have `"ok": true`.
5. `python -m safereach skill`. This writes `safereach/SKILL.md` in `.claude/skills` and `.agents/skills`
   in your user folder. Do this step again if you move the project folder.
6. In Orca: Settings > Agents > Agent permissions > **Manual**. The Orca default lets agents run commands without
   a question. Also, Settings > Terminal: use PowerShell or Command Prompt, not WSL.
7. Start a **new** Claude Code or Codex session in Orca. Ask: `Use safereach to find 3 X posts about python.`
8. Approve a command only if it starts with `python -I "C:/safereach/run.py"`, followed by `x`, `reddit` or `linkedin`.

## Audit

```
python -m unittest                          tests
python tools/audit.py                       code, Python, SBOM and the selected browser
python tools/audit.py --browser chrome      the same, for Chrome
python tools/sbom.py                        write sbom.cdx.json again after a code change
```

**The audit fails with CloakBrowser.** Read [SECURITY.md](SECURITY.md) before you use it.
