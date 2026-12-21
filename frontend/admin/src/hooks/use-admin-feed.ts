import { useQuery } from "@tanstack/react-query";

// Only the mounted page polls. Do not retain customer details across navigation.
export function useAdminFeed<T>(name: string, read: () => Promise<T>, enabled = true) {
  return useQuery({
    queryKey: ["admin-feed", name],
    queryFn: read,
    enabled,
    gcTime: 0,
    retry: false,
    refetchInterval: 15000,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: "always",
  });
}
