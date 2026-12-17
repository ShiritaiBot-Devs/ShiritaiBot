import { useEffect, useState } from "react";

/** The query cache owns the bytes. Each mounted preview owns its object URL. */
export function useImageUrl(image: Blob | undefined) {
  const [url, setUrl] = useState("");
  useEffect(() => {
    if (!image) return;
    const next = URL.createObjectURL(image);
    setUrl(next);
    return () => URL.revokeObjectURL(next);
  }, [image]);
  return image ? url : "";
}
