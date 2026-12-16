"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { Group, MembersPayload } from "@/types";
import { Card } from "@/components/shared/Card";
import { Button } from "@/components/shared/Button";
import { Badge } from "@/components/shared/Badge";
import { Notice } from "@/components/shared/Notice";

type TagResult = {
  ok: boolean;
  known_members?: number;
  tagged?: number;
  mentioned?: number;
  messages?: number;
  batches?: Array<{ ok: boolean; mentions?: number; chars?: number; error?: string }>;
  message?: string;
};

type SyncResult = { ok: boolean; synced?: number; added?: number; known?: number; message?: string };

export function GroupMentionsComposer({ groups }: { groups: Group[] }) {
  const [groupId, setGroupId] = useState(String(groups[0]?.id || ""));
  const [members, setMembers] = useState<MembersPayload | null>(null);
  const [message, setMessage] = useState("");
  const button_label_default = "Jazmin se baat kro 💬";
  const [buttonLabel, setButtonLabel] = useState(button_label_default);
  const [welcomeEnabled, setWelcomeEnabled] = useState(true);
  const [busy, setBusy] = useState(false);
  const [syncBusy, setSyncBusy] = useState(false);
  const [toggling, setToggling] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [tagResult, setTagResult] = useState<TagResult | null>(null);
  const [syncResult, setSyncResult] = useState<SyncResult | null>(null);

  // Load the group's stored welcome template + button label + enabled state.
  useEffect(() => {
    if (!groupId) { setMembers(null); setMessage(""); return; }
    let active = true;
    void api.group(groupId).then((response) => {
      if (!active) return;
      if (response.data?.group) {
        const g = response.data.group;
        setMessage(String(g.business?.welcome_message || ""));
        setButtonLabel(String(g.business?.welcome_button_label || button_label_default));
        setWelcomeEnabled(g.settings?.welcome_enabled !== false);
      }
    });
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

  const saveWelcome = async () => {
    setBusy(true);
    setError("");
    setNotice("");
    const r1 = await api.groupSettings({ group_id: Number(groupId), key: "welcome_message", value: message });
    if (r1.error) { setBusy(false); setError(r1.error); return; }
    const r2 = await api.groupSettings({ group_id: Number(groupId), key: "welcome_button_label", value: buttonLabel });
    setBusy(false);
    if (r2.error) { setError(r2.error); return; }
    setNotice("Welcome template saved.");
  };

  // Enabled toggle autosaves IMMEDIATELY (no Save needed to stop welcomes).
  const toggleWelcome = async (next: boolean) => {
    setWelcomeEnabled(next);
    setToggling(true);
    setError("");
    setNotice("");
    const result = await api.groupSettings({ group_id: Number(groupId), key: "welcome_enabled", value: String(next) });
    setToggling(false);
    if (result.error) {
      setError(result.error);
      setWelcomeEnabled(!next);
      return;
    }
    setNotice(next ? "Welcome enabled (saved immediately)." : "Welcome disabled (saved immediately) — group silent rahega, no join/goodbye.");
  };

  const tagAll = async () => {
    setError("");
    setTagResult(null);
    setNotice("");
    if (!groupId || !message.trim()) {
      setError("Pehle group select karein aur message template likhein.");
      return;
    }
    if (!window.confirm(`Tag all (${knownMembers.length} known) members in ${selectedGroup?.name || groupId}?`)) return;
    setBusy(true);
    const response = await api.tagAll(groupId, { text: message.trim(), button_label: buttonLabel.trim() || button_label_default });
    setBusy(false);
    if (response.error || !response.data?.ok) {
      setError(response.error || response.data?.message || "Telegram did not complete the send.");
      if (response.data) setTagResult(response.data as TagResult);
      return;
    }
    setTagResult(response.data as TagResult);
    setNotice(`Message sent — ${response.data.tagged ?? response.data.mentioned ?? 0} member(s) tagged in ${response.data.messages ?? 0} messages`);
  };

  const syncMembers = async () => {
    setError("");
    setSyncResult(null);
    setNotice("Sync chal raha hai — Telegram se saare members fetch ho rahe hain (bade groups me 1–2 minute lag sakta hai). Tab band na karein…");
    setSyncBusy(true);
    const response = await api.syncMembers(groupId);
    setSyncBusy(false);
    if (response.error || !response.data?.ok) {
      setError(response.error || response.data?.message || "Sync failed.");
      if (response.data) setSyncResult(response.data as SyncResult);
      return;
    }
    setSyncResult(response.data as SyncResult);
    setNotice(`Sync done — ${response.data.synced ?? 0} members mile, ${response.data.added ?? 0} naye added · known total ${response.data.known ?? 0}`);
    const refreshed = await api.members(groupId);
    if (refreshed.data?.ok) setMembers(refreshed.data);
  };

  return (
    <Card title="Group Welcome Message" subtitle="Welcome template + label save karein, chirya members sync karke sabko mention karein.">
      <div className="stack">
        {error && <Notice onDismiss={() => setError("")}>{error}</Notice>}
        {notice && <Notice kind="success" onDismiss={() => setNotice("")}>{notice}</Notice>}
        {tagResult && (
          <Notice kind={tagResult.ok ? "success" : "warning"}>
            Tagged {tagResult.tagged ?? tagResult.mentioned ?? 0} of {tagResult.known_members ?? knownMembers.length} members in {tagResult.messages ?? tagResult.batches?.length ?? 0} message(s).
            {tagResult.batches?.some((batch) => !batch.ok) && ` Failed: ${tagResult.batches.filter((batch) => !batch.ok).map((batch) => batch.error || "Telegram send failed").join("; ")}`}
          </Notice>
        )}
        {syncResult && (
          <Notice kind={syncResult.ok ? "success" : "warning"}>
            Sync: {syncResult.synced ?? 0} fetched · {syncResult.added ?? 0} added · {syncResult.known ?? 0} known.
          </Notice>
        )}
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
              <span className="fineprint">Bot API member list nahi deta — Sync (MTProto) ya events se aate hain.</span></div>
          </div>
        </div>
        <div className="field">
          <label htmlFor="welcome-template">Welcome message template</label>
          <textarea id="welcome-template" value={message} onChange={(event) => setMessage(event.target.value)} placeholder="Welcome {group_name}! Sab {mention} — ..." rows={4} maxLength={1800} />
          <p className="fineprint">Placeholders: <code>{"{mention}"}</code> (saare members), <code>{"{group_name}"}</code>, <code>{"{member_count}"}</code>. <code>{"{mention}"}</code> na likhein to mentions message ke upar prefix honge. Lambi list auto-split hoti hai (har message ≤4096 chars).</p>
        </div>
        <div className="form-grid">
          <div className="field"><label htmlFor="welcome-button-label">Button label</label>
            <input id="welcome-button-label" value={buttonLabel} onChange={(event) => setButtonLabel(event.target.value)} maxLength={64} placeholder={button_label_default} /></div>
          <div className="field">
            <label>Welcome enabled</label>
            <div className="row">
              <button
                type="button"
                role="switch"
                aria-checked={welcomeEnabled}
                aria-label="Welcome enabled"
                className={`switch ${welcomeEnabled ? "on" : ""}`}
                disabled={toggling || !groupId}
                onClick={() => void toggleWelcome(!welcomeEnabled)}
              >
                <span className="switch-knob" />
              </button>
              <span className="fineprint">Toggle turant save hota hai. OFF = no join welcome, no goodbye.</span>
            </div>
          </div>
        </div>
        <div className="row">
          <Button icon="check" loading={busy} disabled={!groupId} onClick={() => void saveWelcome()}>Save</Button>
          <Button icon="broadcast" loading={busy} disabled={!groupId || !knownMembers.length} onClick={() => void tagAll()}>Tag all members in group</Button>
          <Button icon="refresh" variant="secondary" loading={syncBusy} disabled={!groupId} onClick={() => void syncMembers()}>Sync members from Telegram</Button>
          <Badge tone="neutral">{message.length}/1800 characters</Badge>
        </div>
        <p className="fineprint">Inline button URL server khud banata hai: bot ke t.me deep link par (<code>?start=welcome_&lt;group&gt;</code>). Bots kabhi tag nahi hote.</p>
      </div>
    </Card>
  );
}
