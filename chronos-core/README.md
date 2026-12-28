# Chronos Core

Hermes can propose a goal or Markdown note. Press **F8** in the `chronos-chat` window to review it in the owner panel. PostgreSQL stores approved revisions and Obsidian displays the latest approved Markdown in `Goals/` or `Notes/`. Semantic search ranks current approved goals and notes in PostgreSQL using pgvector and a small English embedding model running in the VM.

The VM setup needs the `hermes` and `chronoscore` users, the socket-only `chronos` database with pgvector, and the `/srv/chronos/vault` vault.

## Install or update the VM

1. Close any active Hermes chats. Extract the current project ZIP into a fresh folder in Ubuntu. Open Terminal in the extracted `chronos-core` folder from your normal Ubuntu account and run:

   ```bash
   sudo bash install.sh
   ```

   The installer checks PostgreSQL and pgvector, sets up semantic search and the local Chronos sockets, and starts the draft cleanup timer. Existing approved revisions stay intact. Old unanswered drafts expire under the new policy.
2. Sign out of Ubuntu and sign in again so your normal account picks up the new approval group. Keep the dedicated `hermes` account outside the owner review and administrator groups.
3. If Hermes is already connected to Chronos, the existing tool names and MCP server address stay the same. Run `hermes mcp configure chronos` as the Hermes user to enable the new memory tools. For a new Hermes installation, run:

   ```bash
   sudo -iu hermes
   export PATH="$HOME/.local/bin:$PATH"
   /opt/chronos-core/venv/bin/python /opt/chronos-core/chronos.py check-mcp
   hermes mcp add chronos --command /usr/bin/socat --args STDIO UNIX-CONNECT:/run/chronos-core.sock
   exit
   ```

   Enable `propose_goal`, `get_goal`, `propose_note`, `get_note`, `search_memories`, `get_memory_file`, `propose_memory_file`, `remember_note`, `remember_memory`, `list_note_folders`, `create_note_folder`, and `move_note`. If you use the project SOUL template, update your guest copy from [chronos-soul.md](chronos-soul.md). [Hermes MCP setup](https://hermesagent.com/docs/user-guide/features/mcp)

## Use the owner review panel

1. From your **normal Ubuntu account**, run `chronos-chat`. To resume a previous conversation, run `chronos-chat sessions` and select it. The launcher opens Hermes under its dedicated account inside this terminal. Ubuntu may request your password at launch.
2. Ask Hermes to save a goal or Markdown note. When Hermes returns the proposal number, press **F8** in that window. Select the numbered item in the **Chronos owner review** popup and read the stored draft. For a long note, scroll and press `q` to leave the preview.
3. Enter **y** to approve and publish to Obsidian or **n** to discard the full draft from PostgreSQL. Press Enter to close without a decision. Unanswered drafts become ineligible for approval after 15 minutes, and periodic cleanup removes their stored contents. An approved revision remains in history.

The owner review socket is available to your Ubuntu account via the `chronos-approvers` group. Hermes uses a different socket to propose and look up records. Use the F8 popup for the approval decision and tell Hermes when you finish so it can look up the result.

For terminal fallback, review a note from your normal Ubuntu account with `sudo -u chronoscore /opt/chronos-core/venv/bin/python /opt/chronos-core/chronos.py show-note ID`. Use `approve-note` in place of `show-note` to approve it. Use `show` and `approve` for goals. If approval succeeds and Obsidian publication fails, check the vault permissions and rerun the matching `publish-note NOTE_KEY` or `publish GOAL_KEY` command with the same executable.

## Save and revise a personal profile

Ask Hermes to stage the approved profile draft as a note under `personal-profile`. Review it with F8 and open `Notes/personal-profile.md` in Obsidian. Notes support up to 12,000 Markdown characters each.

Quit the current Hermes conversation and start a fresh `chronos-chat`. Ask Hermes to load the approved `personal-profile` note. For a revision, ask it to change the relevant details and then approve the new draft. Ask for the revision IDs to recall an earlier approved version.

The same workflow works for goals. For example, ask Hermes to stage a goal under `camera-goal`, review it with F8, then use `get_goal` in a fresh chat to recall it.

## Update Hermes memory through Chronos

- **SOUL.md** is owner-managed standing guidance. Edit `~/.hermes/SOUL.md` from the Hermes account, then start a fresh chat to load the change. [Hermes personality guide](https://hermesagent.com/docs/user-guide/features/personality#where-to-edit-it)
- **USER.md** holds short personal preferences. **MEMORY.md** holds compact observations and conventions. Ask Hermes to read the current entries with `get_memory_file`, then use `propose_memory_file` with the updated entry list. Chronos keeps Hermes's entry format and uses the default budgets of 1,375 characters for USER.md and 2,200 for MEMORY.md.
- Review the exact file and draft with **F8**. Chronos saves the file and records the approved revision in PostgreSQL. If the file changed after the proposal was prepared, ask Hermes to fetch it and propose the revision again. Start a fresh chat to load approved changes into Hermes's context.
- To route profile writes through Chronos in the CLI, switch off the built-in **Memory** toolset in `hermes tools`. Leave the `memory.memory_enabled` and `memory.user_profile_enabled` configuration settings enabled so Hermes still loads the files. `hermes config set memory.write_approval true` also keeps Hermes's own approval requirement for any native memory tools or background reviews that are active elsewhere. [Hermes memory configuration](https://hermesagent.com/docs/user-guide/features/memory#configuration)

Use `propose_note` to create or revise other Markdown topics managed in Chronos's Obsidian **Notes** folder. The Hermes memory tools target USER.md and MEMORY.md.

## Organize notes in Obsidian

Ask Hermes to create a category such as **Learning**, **Career**, or **Personal**. Each category is a real subfolder under `Notes/`. Hermes can select a category when saving a new note.

To refile an existing Chronos note, ask Hermes to move it by title or key. Chronos keeps the key and Markdown content and records the new location as a revision. Moves follow the current memory mode. Automatic mode saves directly, and review mode stages the move for F8. Later content edits keep the selected folder unless another is specified. Ask to move a note back to **Notes** to return it to the root.

Example: “Create a Learning folder in Obsidian and move my Linux learning log there.”

## Automatic memory

From the extracted code, run `sudo bash install.sh --automatic-memory` to enable automatic Chronos memory. As the Hermes account, run `hermes mcp configure chronos` to enable `remember_note` and `remember_memory`. Start a fresh `chronos-chat`. Use the current [Chronos SOUL template](chronos-soul.md) as a reference if an older customized SOUL.md still instructs Hermes to request approval for every memory.

- Hermes can save meaningful notes and concise memory entries during conversation. Chronos records automatic revisions in PostgreSQL and puts Markdown notes in Obsidian. `get_note` shows their save source and revision history.
- Short, durable preferences go to USER.md. Established observations and conventions go to MEMORY.md. Use a note for longer context, a lesson, or the reasons behind a decision. A trial can be remembered with its intended review point while its adoption remains open.
- Chronos rejects automatic writes while the setting is off. Goal changes go through F8. The owner edits SOUL.md directly. Run `sudo bash install.sh --review-memory` to switch routine memory back to F8. Upgrades without either flag retain the selected mode.

## Search by meaning

In a fresh chat, describe a stored detail in your own words and ask Hermes to use Chronos semantic search. Check for a `search_memories` call and the expected record. Search indexes newly approved notes and goals when needed and returns excerpts and record keys.

The embedding model runs on the VM CPU, with PostgreSQL and the Obsidian vault inside the VM. Hermes still sends its chat context and tool results to its configured conversation model.
