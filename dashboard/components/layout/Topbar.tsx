"use client";

import { useEffect, useState } from "react";
import { usePathname } from "next/navigation";
import { Icon } from "@/components/shared/Icon";
import { Badge } from "@/components/shared/Badge";
import { Button } from "@/components/shared/Button";
import { getDashboardToken, setDashboardToken } from "@/lib/api";

const titles: Record<string, string> = {
  "/": "Dashboard",
  "/groups": "Groups",
  "/owners": "Owners & Permissions",
  "/broadcasts": "Broadcasts",
  "/ai-chats": "AI Chats",
  "/tasks": "Task Execution",
  "/settings": "Settings",
};

function titleFor(pathname: string): string {
  if (titles[pathname]) return titles[pathname];
  if (pathname.startsWith("/groups/")) return "Group Details";
  return "Ishani Control Center";
}

export function Topbar({
  onMenu,
  role,
  connected,
  onTokenSaved,
}: {
  onMenu: () => void;
  role: "master" | "group" | "unknown";
  connected: boolean | null;
  onTokenSaved?: () => void;
}) {
  const pathname = usePathname();
  const [tokenOpen, setTokenOpen] = useState(false);
  const [tokenValue, setTokenValue] = useState("");
  const [hasToken, setHasToken] = useState(false);

  useEffect(() => {
    setHasToken(Boolean(getDashboardToken()));
  }, [role, tokenOpen]);

  return (
    <header className="topbar">
      <button className="icon-btn menu-btn" onClick={onMenu} aria-label="Open menu">
        <Icon name="menu" size={20} />
      </button>
      <div className="topbar-title">
        <h1>{titleFor(pathname)}</h1>
        <span>Ishani / {pathname === "/" ? "overview" : pathname.replace(/^\//, "")}</span>
      </div>
      <div className="topbar-right">
        <Badge tone={connected === true ? "ok" : connected === false ? "bad" : "neutral"}>
          <span className="dot" /> {connected === true ? "Bot online" : connected === false ? "Bot offline" : "Checking"}
        </Badge>
        <Badge tone={role === "master" ? "info" : "neutral"}>
          {role === "master" ? "Master" : role === "group" ? "Owner" : "Guest"}
        </Badge>
        {role !== "master" && (
          <Button
            variant="secondary"
            size="sm"
            icon="shield"
            onClick={() => { setHasToken(Boolean(getDashboardToken())); setTokenOpen((open) => !open); }}
          >
            {hasToken ? "Token saved" : "Admin token"}
          </Button>
        )}
      </div>
      {tokenOpen && role !== "master" && (
        <div className="topbar-token-row" style={{ display: "flex", gap: 8, alignItems: "center", width: "100%", paddingTop: 8 }}>
          <input
            type="password"
            value={tokenValue}
            onChange={(event) => setTokenValue(event.target.value)}
            placeholder="Master token paste karein (WEB_TOKEN ya /webtoken se mila hua)"
            autoComplete="off"
            style={{ flex: 1 }}
            aria-label="Master token"
          />
          <Button
            size="sm"
            icon="check"
            onClick={() => {
              setDashboardToken(tokenValue);
              setHasToken(Boolean(tokenValue.trim()));
              setTokenOpen(false);
              onTokenSaved?.();
            }}
          >
            Login
          </Button>
          {hasToken && (
            <Button
              variant="secondary"
              size="sm"
              onClick={() => {
                setDashboardToken("");
                setTokenValue("");
                setHasToken(false);
                onTokenSaved?.();
              }}
            >
              Logout
            </Button>
          )}
        </div>
      )}
    </header>
  );
}
