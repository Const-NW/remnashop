import { useState } from "react";

import { readStorage, writeStorage } from "@shared/lib/safe-storage";

interface ListSort<T extends string> {
  by: T;
  descending: boolean;
}

/** A list's sort, remembered per browser. A stored column missing from `columns` falls back to `initial`. */
export function useStoredSort<T extends string>(
  list: string,
  columns: readonly T[],
  initial: ListSort<T>,
): [ListSort<T>, (sort: ListSort<T>) => void] {
  const key = `remnashop_sort_${list}`;
  const [sort, setSort] = useState<ListSort<T>>(() => {
    const [stored, direction] = readStorage(key)?.split(":") ?? [];
    const by = columns.find((column) => column === stored);
    return by ? { by, descending: direction === "desc" } : initial;
  });

  return [
    sort,
    (next) => {
      setSort(next);
      writeStorage(key, `${next.by}:${next.descending ? "desc" : "asc"}`);
    },
  ];
}
