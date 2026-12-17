import { useWorkspaceDraft } from "../providers/ConfigDraftProvider";
import { BrandWordmark } from "./BrandWordmark";

export function WorkspaceWordmark() {
  const { saved } = useWorkspaceDraft();
  const paradigm = saved?.settings.collaboration?.paradigm ?? "pragmatism";
  return (
    <>
      <BrandWordmark />
      {saved && (
        <span className="brand-paradigm" data-paradigm={paradigm}>
          -{paradigm.toUpperCase()}-
        </span>
      )}
    </>
  );
}
