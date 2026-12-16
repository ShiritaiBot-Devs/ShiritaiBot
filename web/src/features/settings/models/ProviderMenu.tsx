import * as Menu from "@radix-ui/react-dropdown-menu";
import { Plus } from "lucide-react";
import { useTranslation } from "react-i18next";
import {
  PROVIDER_PRESETS,
  type ProviderPreset,
} from "../../../config/provider-presets";
import { tx } from "../../../i18n";
export function ProviderMenu({
  onSelect,
}: {
  onSelect: (preset: ProviderPreset) => void;
}) {
  const { t } = useTranslation("models");
  return (
    <Menu.Root>
      <Menu.Trigger asChild>
        <button
          type="button"
          className="work-icon"
          aria-label={t("presets.add")}
          title={t("presets.add")}
        >
          <Plus size={16} />
        </button>
      </Menu.Trigger>
      <Menu.Portal>
        <Menu.Content
          className="thread-menu"
          align="end"
          collisionPadding={8}
          sideOffset={4}
          aria-label={t("presets.menu")}
        >
          {PROVIDER_PRESETS.map((p) => (
            <Menu.Item
              key={p.id}
              data-provider-logo={p.logo}
              onSelect={() => onSelect(p)}
            >
              {tx(p.label)}
            </Menu.Item>
          ))}
        </Menu.Content>
      </Menu.Portal>
    </Menu.Root>
  );
}
