# Sagitra on your own computer

Runs the whole app on your Mac, Windows or Linux computer. Your papers, database and
settings stay there. For the AI you either use your own OpenRouter key or run a model
locally with Ollama.

## Install

You need about 15 GB of free disk space and 6 GB of memory for Docker. If Docker is
missing, the installer asks and then installs it: Docker Desktop on Mac and Windows,
Docker Engine on Linux. It also starts Docker when it is not running.

- Saying yes accepts [Docker's terms](https://www.docker.com/legal/docker-subscription-service-agreement).
  Docker Desktop is free for personal use, education and small companies.
- Mac and Linux ask for your password.
- Windows may have to turn on WSL first. Restart when told to, then run the same
  command again.
- On Linux your account is allowed to use Docker, which gives it full control of the
  computer.

Mac and Linux:

```
./install.sh
```

Windows, in PowerShell:

```
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

The first install takes 15 to 30 minutes. It then opens http://localhost:4680 (or the
next free port), where you choose your AI.

## Choosing the AI

**OpenRouter** gives the best results. Paste your key in Settings. You pay OpenRouter
directly.

**Ollama** runs on your computer. Install version 0.12.6 or newer from
[ollama.com](https://ollama.com/download), then pick a model in Settings, which can also
download one. `qwen3:8b` takes about 10 GB of memory at the default 32K context size, on top of
what Docker uses, so it suits computers with 24 GB or more. With 16 GB, choose a smaller
model such as `qwen3:4b` and the 16K context size, or use OpenRouter.
Expect it to be slower and weaker than the OpenRouter models, most of all on long edits.

- On a Mac, use the Ollama app. Docker cannot use the Mac's graphics chip.
- On Linux, Ollama only listens to its own machine, which Docker is not. Either set
  `OLLAMA_HOST=0.0.0.0` for Ollama (and keep port 11434 closed in your firewall), or
  run it inside Docker with `./install.sh --with-ollama`.

## Code projects and Python

Code projects, and Python that the assistant runs for your paper, work in a closed
container with its own network. Code in there cannot reach your files, your home
network, other containers or this app, except for the AI model. In Settings you choose
what it may reach on the internet:

- **Package sites only** (the default): PyPI, npm, conda, crates.io, Go and PyTorch.
- **Any public site**: needed for cloning from GitHub or downloading data. Code the AI
  writes could then also send your project's files somewhere.
- **None**

Up to three run at once, with at most 2 GB of memory each, and they stop after half an
hour without use. Your files stay. To change the limits, set `MAX_RUNNING_SANDBOXES`,
`SANDBOX_MEMORY_MB` or `SANDBOX_CPUS` in `local/.env` and run the installer again.

"Use my computer" in a code project is different: there the agent works directly in a
folder on your computer, with your permissions and your internet connection. After you
switch between OpenRouter and Ollama, stop that program and start it again.

## Voice

The microphone button turns speech into text with Whisper, in a container that has no
internet access. Recordings are not stored. For better accuracy on a fast computer, set
`VOICE_MODEL=medium` in `local/.env` and run the installer again; `base` is faster.

## What leaves your computer

| What | Where it goes |
|---|---|
| Text the AI works on, with OpenRouter | OpenRouter and the company running the model. "Zero retention", on by default, only allows companies that promise not to store it. |
| Text the AI works on, with Ollama | Nowhere |
| Paper searches | The search words go to arXiv, Semantic Scholar, OpenAlex, Crossref and similar services. The AI may write these from your paper, also with Ollama. |
| Package downloads by code projects | The package's name goes to the package site |
| Voice recordings | Nowhere |
| Projects, PDFs, chats, reviews, API keys | Nowhere, apart from what the rows above need |

Paper search without a key shares a small public allowance and is sometimes refused. A free
Semantic Scholar key, added in Settings, fixes that.

There is no analytics, error reporting or sign-in. The browser is told to refuse
connections to any other site.

What this does not protect against: there is no password, so anyone who can use your
computer can open the app. Files and keys are not encrypted beyond what your computer's
own disk encryption gives you. One service, the one that starts code containers, controls
Docker, which amounts to full control of the computer. Only the app's own server can reach
it, and only with a password made during installation.

## Everyday use

On Windows, use `local\sagitra.ps1` in place of `local/sagitra.sh`.

| | |
|---|---|
| `local/sagitra.sh start` / `stop` | Start or stop. It also starts with Docker. |
| `local/sagitra.sh backup` | Save everything except API keys to `local/backups` |
| `local/sagitra.sh restore FILE` | Replace everything with a backup |
| `local/sagitra.sh update` | Back up, then get the new version |
| `local/sagitra.sh logs` | See what went wrong |
| `local/sagitra.sh uninstall` | Remove the app and keep your work |

Backups include code projects and their chats, but not packages installed in them.

Keep `local/.env`. It holds the database password.

**A LaTeX package is missing?** Add its Debian package to `local/.env`, for example
`EXTRA_TEX_PACKAGES=texlive-games`, and run the installer again.

## Not in this version

Live collaboration and sharing, because the app is only reachable from this computer.
Making pictures with AI needs OpenRouter; plots and diagrams do not.
