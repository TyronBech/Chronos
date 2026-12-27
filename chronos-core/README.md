# Chronos Core — save and recall a goal

This release stages a goal from Hermes, saves the approved revision in PostgreSQL, and creates an Obsidian note. The VM setup already needs the `hermes` and `chronoscore` users, the socket-only `chronos` database with `pgvector`, and the `/srv/chronos/vault` vault. Goal lookup in this release uses a key such as `iphone-goal`.

## Updating an installed VM

Quit active Hermes chats, then download and extract the updated code. From the updated `chronos-core` folder, rerun `sudo bash install.sh` as your normal Ubuntu user. Reopen Hermes using your existing MCP configuration.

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

## 3. Save the iPhone goal from Hermes

1. Run `hermes sessions` and select **Plan an iPhone upgrade**, or open a new Hermes chat for a new goal.
2. Ask, “Use Chronos to save my confirmed iPhone plan under `iphone-goal`.” Core shows the proposed goal in an approval panel. Review it, then choose **Yes** to save it to PostgreSQL and publish the Obsidian note.
3. Open **Goals → iphone-goal** in Obsidian. Declining or dismissing the prompt leaves the draft unapproved.

If your Hermes session cannot display the prompt, it returns a pending proposal ID. From your normal Ubuntu terminal, use `sudo -u chronoscore /opt/chronos-core/venv/bin/python /opt/chronos-core/chronos.py show 1` to review the record. Use the same command with `approve` in place of `show` to approve it. Replace `1` with the ID Hermes returned.

If Core reports that the goal is approved but publication failed, run `sudo -u chronoscore /opt/chronos-core/venv/bin/python /opt/chronos-core/chronos.py publish iphone-goal` after checking vault permissions.

## 4. Recall it in a fresh chat

Quit the active Hermes chat and start a fresh one using `hermes chat`, with no resume option. Ask, “Use Chronos to look up `iphone-goal`. What is my spending target and hard ceiling, and why did I change the storage requirement?”

The test passes when the fresh chat shows a Chronos lookup and the answer matches the approved Obsidian note. The existing Hermes conversation is only used to propose the original record. PostgreSQL provides the result in the fresh chat.
