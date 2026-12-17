import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import type { DirectUser } from "../../../api/types";
import type { PageProps } from "../../../pages/common";

export function useAccountAction({ client, act }: PageProps) {
  const cache = useQueryClient();
  const [busy, setBusy] = useState(false);
  async function run(operation: () => Promise<unknown>) {
    setBusy(true);
    try {
      await act(async () => {
        await operation();
        await Promise.all(
          ["dm-users", "access", "tools", "records", "user-capabilities"].map(
            (key) => cache.invalidateQueries({ queryKey: [key] }),
          ),
        );
      });
    } finally {
      setBusy(false);
    }
  }
  return { busy, run, client };
}

export function userLabel(user: DirectUser) {
  return user.display_name && user.display_name !== user.id
    ? user.display_name + " · " + user.id
    : user.id;
}
