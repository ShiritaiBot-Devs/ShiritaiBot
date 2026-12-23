import { ArrowUp, Trash2 } from "lucide-react";
import { useTranslation } from "react-i18next";
import { IconButton } from "./workspace";

export function OrderedRoute({
  ids,
  label,
  name,
  onChange,
}: {
  ids: string[];
  label: string;
  name: (id: string) => string;
  onChange: (ids: string[]) => void;
}) {
  const { t } = useTranslation("models");
  return (
    ids.length > 0 && (
      <ol className="model-route-list" aria-label={label}>
        {ids.map((id, i) => (
          <li key={i}>
            <div>
              <span>{name(id)}</span>
              <IconButton
                disabled={!i}
                label={t("moveUpLabel", { model: id })}
                onClick={() => {
                  const next = [...ids];
                  [next[i - 1], next[i]] = [next[i], next[i - 1]];
                  onChange(next);
                }}
              >
                <ArrowUp size={14} />
              </IconButton>
              <IconButton
                className="work-danger"
                label={t("removeFromRoute", { model: id })}
                onClick={() => onChange(ids.filter((_, j) => j !== i))}
              >
                <Trash2 size={14} />
              </IconButton>
            </div>
          </li>
        ))}
      </ol>
    )
  );
}
