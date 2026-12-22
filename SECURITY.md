# Freehand JP security

脆弱性は公開 Issue に書かず、[非公開の報告フォーム](https://github.com/kosuke0311/FreeHandJP/security/advisories/new)
からお知らせください。パスワード、トークン、会話内容は削除してください。

Report Freehand JP vulnerabilities [privately to the fork maintainer](https://github.com/kosuke0311/FreeHandJP/security/advisories/new).
Include the fork tag or commit, OS, steps to reproduce and impact. Redact credentials and private data.
For problems that also affect upstream Freehand, follow [Microsoft's reporting instructions](https://aka.ms/SECURITY.md).

## What counts as a vulnerability in Freehand

Freehand has no sandbox: the model's commands run with the permissions of the person who started it, and nothing
asks before one runs (see the [security model](docs/security.md)). The following are by design and out of
scope:

- anything a command the model runs does, including reading, changing or sending any file the account can reach;
- the model being steered by hostile content (prompt injection) into running such a command;
- what an MCP server or hook the person configured does.

In scope, for example:

- Freehand itself running code from a folder before the model runs a command there, such as a command named in a
  repository's `.git/config`, or a hook, setting or MCP server taken from a repository;
- `AGENTS.md`, `CLAUDE.md` or project skills from a folder the person has not trusted reaching the model;
- a request to `freehand web` answered without the token, or from another origin or host;
- credentials or tokens written to a log, transcript, trace or export by Freehand itself;
- a flaw in the sign-in flow.
