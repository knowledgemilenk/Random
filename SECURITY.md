# Security

## Protection

| Risk | Protection |
|---|---|
| Hostile package | No third-party packages. A test and the audit examine this. |
| Changed browser file | Fixed CloakBrowser version and SHA-256 hash. A different file does not install. |
| A write operation | `policy.py` has a list of permitted requests. There is no rule to post, like, follow or send a message. For X, the tool sends no request: it reads what the X page gets. |
| Session goes to a different host | The browser gets a DNS result only for the hosts of that one site. |
| A different program controls the browser | Control goes through a private pipe. No network port opens. |
| Hostile web page | The Chromium sandbox stays on. Our functions run in an isolated world. Downloads and extensions are off. |
| One site gets the session of another | One browser profile for each site. |
| Hostile project folder | Agents use `python -I run.py`, so Python loads no file from the current folder. |
| Session keys in logs | Hidden prompt. Keys are not accepted as arguments. Error messages do not contain them. |
| Hostile instructions in a post | The tool removes invisible characters and marks the output as untrusted. |
| Account block | One command at a time, 10 seconds between commands, and a one-hour stop after a block. |

## Risks that remain

1. **CloakBrowser is old.** Version 146.0.7680.177.5 is the last version that starts without a license key.
   Known vulnerabilities, some of them exploited, probably apply to it. In December 2026 the vendor also offered
   a build on Chromium 159 with a free key (an email address is necessary). This tool does not support that build:
   it contacts the vendor's license server at every start, and our host list blocks that server.
2. **The CloakBrowser browser is closed source.** Only its wrapper is open (MIT). The browser holds your sessions. The host list is an option that the browser itself
   obeys, so it does not protect you from a hostile browser. Use secondary accounts, and a virtual machine if you can.
3. **Malware on your computer.** A program that runs as your Windows user can read the profile folder and can
   possibly decrypt the cookies. We did not examine how CloakBrowser encrypts its cookies.
4. **Prompt injection.** Marked text can still influence a model. Do not give the agent the power to act on it
   without your approval. In Orca, set the agent permissions to Manual.
5. **The sites.** Their rules usually do not permit automation, and they can block an account.
6. **The login window** can also reach Google, Apple and CAPTCHA hosts, because login pages need them.

`safereach setup --browser chrome` removes risks 1 and 2.

The host list needs a direct connection, so the tool does not use a proxy.

## If a session key leaks

Run `python -m safereach logout SITE`. Then end all sessions in the security settings of the site.
