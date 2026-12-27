# Chronos Core — save and recall a goal

This release stages a goal from Hermes, saves the approved revision in PostgreSQL, and creates an Obsidian note. The VM setup already needs the `hermes` and `chronoscore` users, the socket-only `chronos` database with `pgvector`, and the `/srv/chronos/vault` vault. Goal lookup in this release uses a key such as `iphone-goal`.

## 1. Transfer and install

1. Upload `chronos-core.zip` to your Restricted Google Drive location on Windows. Use your Ubuntu browser to download it inside the VM. In Ubuntu Files, open Downloads and extract the archive. The extracted folder is `chronos-core`.
2. Open Ubuntu Terminal under your normal Ubuntu account. If you are still in Hermes chat, enter `/quit`, then type `exit` at the `hermes@Chronos` shell to return to your own account.
3. Run these lines separately.

```bash
cd ~/Downloads/chronos-core
sudo bash install.sh
```

The installer installs the Python and socket relay packages, checks that peer authentication and `pgvector` work, creates the Chronos goal table, and starts the local socket. The final status should include `active`.

## 2. Connect Hermes

In the same terminal, enter a fresh login shell for the Hermes user. This picks up the socket access group added by the installer.

```bash
sudo -iu hermes
export PATH="$HOME/.local/bin:$PATH"
/opt/chronos-core/venv/bin/python /opt/chronos-core/chronos.py check-mcp
hermes mcp add chronos --command /usr/bin/socat --args STDIO UNIX-CONNECT:/run/chronos-core.sock
hermes config set platform_toolsets.cli '["clarify", "mcp-chronos"]'
```

The connectivity check should print `Chronos MCP and PostgreSQL lookup verified.` It does not create a goal.

If the MCP setup shows a tool picker, enable `propose_goal` and `get_goal`, then save the connection. Hermes runs the relay as `hermes`. The Core process on the socket runs as `chronoscore` and connects to PostgreSQL as that user. [Hermes MCP setup](https://hermesagent.com/docs/user-guide/features/mcp)

If `hermes mcp add` cannot detect the tools, run `id` in the Hermes shell and check for `chronos-mcp` in the group list. A fresh `sudo -iu hermes` gets the new membership. From your normal account, `sudo systemctl status chronos-core.socket` should show that the socket is listening.

## 3. Propose and approve the iPhone goal

1. Run `hermes sessions` and select **Plan an iPhone upgrade**. If your version lists sessions in the terminal instead, start it with `hermes chat --resume` followed by the session ID. Ask, “Use the Chronos `propose_goal` tool to save the confirmed iPhone plan in this conversation under `iphone-goal`. Keep the spending target, hard ceiling, storage change and reason, and tentative dates separate. Tell me the proposal ID.”
2. Hermes should report **approval_required** and a number. Open another Ubuntu Terminal tab under your normal Ubuntu account. Replace `1` below with the proposal ID that Hermes actually returned.

```bash
sudo -u chronoscore /opt/chronos-core/venv/bin/python /opt/chronos-core/chronos.py show 1
```

3. Review the proposed values against your plan. If anything is wrong, correct it in Hermes and review the new proposal. If it is correct, approve that ID.

```bash
sudo -u chronoscore /opt/chronos-core/venv/bin/python /opt/chronos-core/chronos.py approve 1
```

The approval command should report a note at `/srv/chronos/vault/Goals/iphone-goal.md`. Open **Goals → iphone-goal** in the Chronos Obsidian vault. Check the storage change and reasoning, spending target, and ceiling. If the command reports the goal was approved but publication failed, fix the vault access and rerun publication with `sudo -u chronoscore /opt/chronos-core/venv/bin/python /opt/chronos-core/chronos.py publish iphone-goal`.

## 4. Recall it in a fresh chat

Quit the active Hermes chat and start a fresh one using `hermes chat`, with no resume option. Ask, “Use Chronos to look up `iphone-goal`. What is my spending target and hard ceiling, and why did I change the storage requirement?”

The test passes when the fresh chat shows a Chronos lookup and the answer matches the approved Obsidian note. The existing Hermes conversation is only used to propose the original record. PostgreSQL provides the result in the fresh chat.
