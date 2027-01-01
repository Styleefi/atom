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
stand-in in that directory.

The check reads no subcommand or flag name, so a new command needs no entry.
For cases of what it does with an argument, a file an argument names and
standard input, see the tests in `meta/harness/post_path_guard/tests/`
(`test_check.py`, `test_shim.py`).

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
message reported. A call that trips it on a path it does not send (a clone
or download destination) is released the same way. Another count, or a
refused source, stays blocked.

**Text recorded verbatim.** When the blocked text is another's output that a
rule asks to record as returned, cut each path down to the part inside the
repository, replace a path that points outside it with a marker, and say at
the top of the post what was cut or replaced.

Limits, stated as they are:

- The guard runs only in a session whose SessionStart hook ran with this rule
  present. A session started earlier, a session without `uv`, a `PATH` set
  again inside a command, and a working tree switched to a commit that lacks
  the stand-ins run the real CLI unchecked and print nothing.
  Two tests notice some of this: the stand-ins are executable and identical,
  and, inside a session, `gh` and `glab` resolve to a stand-in.
- The real CLI called by its full path, a post made with another program
  (`curl`, an MCP tool) and commit messages are not checked.
- Text the CLI takes from a source no argument names (an editor opened by
  `--editor`, a tag annotation read by `--notes-from-tag`) can pass.
- Scope boundary, accepted by the owner in PR #252 (2026-12-20): see
  `test_scope_boundary_file_name_is_not_matched` in
  `meta/harness/post_path_guard/tests/test_check.py`.
- A listed root directly after a letter that is not ASCII
  (`로그는/tmp/build.log`) can pass.
- A listed root glued to a flag of more than one letter
  (`-isystem/tmp/inc`, `tar -xf/tmp/a.tar`), or to a one-letter flag right
  after a `\n` written out in a JSON body, can pass.
- A path right after some written-out escapes (`\f/tmp/x`, `\u007f/tmp/x`,
  `\u0020/tmp/x`) can pass.
- A path inside strikethrough (`~~/tmp/x~~`) can pass.
- A file over 8 MiB or holding a NUL byte is not a body and is not checked.
- A file can go unread, its name checked as text only, when the check does
  not find the name in the argument (flags grouped before the name, a name
  with a suffix the CLI strips), and standard input can go unchecked when a
  command reads it without an argument naming it or under a name the stand-in
  does not know (`/dev/./stdin`).
- Standard input an argument names can still go unchecked: when it holds a
  NUL byte, is over 8 MiB, or is neither a pipe nor a file (a socket).
- Content read through a name of standard output or standard error
  (`--body-file /dev/fd/2`) can pass.
- A path in an encoded form (base64 file content sent through the API) can
  pass.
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
