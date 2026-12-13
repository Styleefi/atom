---
id: post-path-guard
tier: convention
enforce: hook
deployed-to: .claude/settings.json
blocking: false
---

# Post path guard (no local absolute path in what `gh` and `glab` send)

`blocking: false` selects the wrapper of the SessionStart hook and says nothing
more. What stops a post is not the hook but two programs the hook puts in
front of the real CLIs.

The SessionStart hook (`meta/harness/post_path_guard/`) writes one line to the
session's environment file: it puts `meta/harness/post_path_guard/bin/` first
on `PATH`. From then on every `gh` and `glab` a Bash call of that session
runs — in a loop, behind a variable, inside `$( )`, from a subagent — is the
stand-in in that directory. The stand-in checks what it was given, then
replaces itself with the real CLI, with the same arguments, standard input and
working directory. On a hit it prints what it found and exits 42 without
running the real CLI.

The check reads no subcommand or flag name, so a new command needs no entry:

- Every argument of every call is checked, reads included.
- An argument that names an existing regular file — whole, after its first
  `=`, after its first `@`, or after a two-character flag — is not checked as
  text; the file's content is. A file over 8 MiB or holding a NUL byte is not
  a body and is not checked.
- Any other argument is checked as text, a directory's name and a path that
  does not exist yet included: a clone or download destination under a listed
  root is a hit, and is released like any other.
- An argument that names standard input — `-`, `/dev/stdin` or `/dev/fd/0`,
  alone or after `=`, `@` or a two-character flag — means standard input: when
  it is a pipe or a file it is copied, checked and handed on. Any other
  standard input is left to the real CLI unread, because `-` does not always
  mean standard input and an input that never ends would hang the call.
- A source that is neither a regular file nor a directory (a FIFO, a process
  substitution) cannot be read twice and is refused.

What counts as a local path: a home-directory shape (`home` or `Users` between
separators, then a name; forward slash, backslash or doubled backslash;
wherever it sits in the text), the roots `/root/`, `/tmp/`, `/var/tmp/`,
`/run/user/`, `/mnt/<letter>/`, `/var/folders/`, `/private/` where a path can
start, the slug of a home path (`-home-<name>-`), and this machine's home
directory and repository root as read when the check runs. A `~`-relative
path, a system path and absolute paths in general do not count.

**Release.** Text that trips the check without being a path on a machine — an
example, a pattern being described — is sent by putting
`ATOM_PATH_REVIEWED=<n>` before the command, `<n>` being the count the block
message reported. Another count, or a refused source, stays blocked.

**Text recorded verbatim.** When the blocked text is another's output that a
rule asks to record as returned, cut each path down to the part inside the
repository, replace a path that points outside it with a marker, and say at
the top of the post what was cut or replaced.

Limits, stated as they are:

- The guard runs only in a session whose SessionStart hook ran with this rule
  present. A session started earlier, a session without `uv`, and a `PATH`
  set again inside a command run the real CLI unchecked and print nothing.
  Two tests notice some of this: the stand-ins are executable and identical,
  and, inside a session, `gh` and `glab` resolve to a stand-in.
- The real CLI called by its full path, a post made with another program
  (`curl`, an MCP tool) and commit messages are not checked.
- An argument whose text is itself the path of an existing file is taken for
  a file to read, so that path is sent unchecked when the CLI treats the
  argument as text.
- A file named in a shape other than the four above (flags grouped before the
  name, a name with a suffix the CLI strips) is checked as text only, and
  standard input a command reads without an argument naming it is not checked.
- When an argument names standard input and the CLI does not read it, a piped
  standard input is consumed all the same; a loop reading from that pipe sees
  it end.
- A path on another machine that has neither a home shape nor a listed root
  passes.
- When the check itself fails, the stand-in prints a `not checked` line and
  runs the real CLI; a file it cannot read is checked as text instead. With
  standard error closed a block still holds and nothing is printed.
- Standard input that cannot be copied whole (a full disk) stops the call;
  without a place for the copy it goes on unchecked, with a line.
- Seen working on Linux and WSL. macOS is expected to work and has not been
  run. Native Windows is not supported; Windows-shaped paths are matched as
  text.
