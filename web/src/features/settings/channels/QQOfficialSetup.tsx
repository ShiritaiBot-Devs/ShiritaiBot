import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../../../api/client";
import type { AdapterConfig } from "../../../api/types";

export const QQ_CREATE_URL = "https://q.qq.com/qqbot/openclaw/index.html";

export function updateAdapterCredentials(
  item: AdapterConfig,
  previous?: AdapterConfig,
): AdapterConfig {
  if (item.type === "qq_official" && item.app_secret !== previous?.app_secret) {
    const pair = /^(\d+):([^\s:]+)$/.exec(item.app_secret?.trim() ?? "");
    if (pair) return { ...item, app_id: pair[1], app_secret: pair[2] };
  }
  if (
    item.app_secret &&
    previous &&
    (item.type !== previous.type ||
      item.app_id !== previous.app_id ||
      item.domain !== previous.domain)
  ) {
    return { ...item, app_secret: "" };
  }
  return item;
}

export function QQOfficialSetup({
  item,
  client,
  saved,
}: {
  item: AdapterConfig;
  client: ApiClient;
  saved: boolean;
}) {
  const { t } = useTranslation("adapters");
  const chats = useQuery({
    queryKey: ["qq-official-chats", item.id, item.app_id],
    queryFn: () => client.qqOfficialChats(item.id),
    enabled: saved,
    refetchInterval: 10000,
  });
  return (
    <div className="adapter-connection">
      <p>
        <a href={QQ_CREATE_URL} target="_blank" rel="noreferrer">
          {t("qqSetup.create")}
        </a>
      </p>
      <p>{t("qqSetup.findId")}</p>
      {item.qq_transport === "webhook" && (
        <p>
          {t("callbackPath")}{" "}
          <code>/api/adapters/qq-official/{item.id}/callback</code>
        </p>
      )}
      {!!chats.data?.length && (
        <details className="ui-details">
          <summary>{t("qqSetup.knownChats")}</summary>
          <ul className="list-none p-0">
            {chats.data.map((chat) => (
              <li key={chat.session} className="ui-record">
                {chat.name && <span>{chat.name} · </span>}
                <code>{chat.session.split("/").at(-1)}</code>
                {" · "}
                {t(
                  chat.session.startsWith("group:")
                    ? "qqSetup.group"
                    : "qqSetup.private",
                )}
                {" · "}
                {t(
                  chat.present === false
                    ? "qqSetup.left"
                    : chat.active_messages === false
                      ? "qqSetup.pushDisabled"
                      : chat.active_messages === true
                        ? "qqSetup.pushEnabled"
                        : "qqSetup.pushUnknown",
                )}
                {chat.full_messages && (
                  <>
                    {" · "}
                    {t("qqSetup.fullMessages")}
                  </>
                )}
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}
