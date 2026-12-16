"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { Group, MembersPayload } from "@/types";
import { Card } from "@/components/shared/Card";
import { Button } from "@/components/shared/Button";
import { Badge } from "@/components/shared/Badge";
import { Notice } from "@/components/shared/Notice";

type SendResult = {
  ok: boolean;
  known_members?: number;
  mentioned?: number;
  batches?: Array<{ ok: boolean; mentions: number; error?: string }>;
};

export function GroupMentionsComposer({ groups }: { groups: Group[] }) {
  const [groupId, setGroupId] = useState(String(groups[0]?.id || ""));
  const [members, setMembers] = useState<MembersPayload | null>(null);
  const [message, setMessage] = useState("");
  const [buttonText, setButtonText] = useState("");
  const [buttonUrl, setButtonUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<SendResult | null>(null);

  useEffect(() => {
    if (!groupId) { setMembers(null); return; }
    let active = true;
    void api.members(groupId).then((response) => {
      if (!active) return;
      if (response.error || !response.data?.ok) {
        setError(response.error || response.data?.message || "Could not load tracked members.");
        setMembers(null);
      } else {
        setError("");
        setMembers(response.data);
      }
    });
    return () => { active = false; };
  }, [groupId]);

  const knownMembers = members?.known_members || [];
  const selectedGroup = groups.find((group) => String(group.id) === groupId);

  const send = async () => {
    setError("");
    setResult(null);
    if (!groupId || !message.trim() || !buttonText.trim() || !buttonUrl.trim()) {
      setError("Choose a group and fill in the message, button label, and button URL.");
      return;
    }
    if (!window.confirm(`Send this message and mention ${knownMembers.length} tracked members in ${selectedGroup?.name || groupId}?`)) return;
    setBusy(true);
    const response = await api.groupMentionBroadcast({
      group_id: Number(groupId), message: message.trim(),
      button_text: buttonText.trim(), button_url: buttonUrl.trim(),
    });
    setBusy(false);
    if (response.error || !response.data?.ok) {
      setError(response.error || response.data?.message || "Telegram did not complete the send.");
      if (response.data) setResult(response.data);
      return;
    }
    setResult(response.data);
  };

  return (
    <Card title="Mention group members" subtitle="Send a message template with an inline button to members observed by the bot.">
      <div className="stack">
        {error && <Notice onDismiss={() => setError("")}>{error}</Notice>}
        {result && <Notice kind={result.ok ? "success" : "warning"}>
          Mentioned {result.mentioned ?? 0} of {result.known_members ?? knownMembers.length} tracked members in {result.batches?.length ?? 0} message(s).
          {result.batches?.some((batch) => !batch.ok) && ` Failed batch: ${result.batches.filter((batch) => !batch.ok).map((batch) => batch.error || "Telegram send failed").join("; ")}`}
        </Notice>}
        <div className="form-grid">
          <div className="field">
            <label htmlFor="mention-group">Group</label>
            <select id="mention-group" value={groupId} onChange={(event) => setGroupId(event.target.value)}>
              {groups.map((group) => <option key={group.id} value={group.id}>{group.name} ({group.id})</option>)}
            </select>
          </div>
          <div className="field">
            <label>Known members</label>
            <div className="row"><Badge tone="neutral">{knownMembers.length} tracked</Badge>
              <span className="fineprint">Telegram does not provide bots a complete member list.</span></div>
          </div>
        </div>
        <div className="field">
          <label htmlFor="mention-template">Message template</label>
          <textarea id="mention-template" value={message} onChange={(event) => setMessage(event.target.value)} placeholder="Write the message to send..." rows={4} maxLength={1800} />
          <p className="fineprint">Placeholders: <code>{"{group_name}"}</code>, <code>{"{member_count}"}</code>. Large lists are sent in batches.</p>
        </div>
        <div className="form-grid">
          <div className="field"><label htmlFor="mention-button-text">Inline button label</label>
            <input id="mention-button-text" value={buttonText} onChange={(event) => setButtonText(event.target.value)} maxLength={64} placeholder="Open details" /></div>
          <div className="field"><label htmlFor="mention-button-url">Inline button URL</label>
            <input id="mention-button-url" value={buttonUrl} onChange={(event) => setButtonUrl(event.target.value)} placeholder="https://example.com" /></div>
        </div>
        <div className="row"><Button icon="broadcast" loading={busy} disabled={!groupId || !knownMembers.length} onClick={() => void send()}>Review and send</Button>
          <Badge tone="neutral">{message.length}/1800 characters</Badge></div>
        <p className="fineprint">Only users observed through Telegram updates are mentioned; untracked members cannot be tagged by the bot.</p>
      </div>
    </Card>
  );
}
