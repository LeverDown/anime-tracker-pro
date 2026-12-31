import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import api from "@/lib/axios";
import { CollectionEntry, UserStats } from "@/types/anime";

export const userKeys = {
  all: () => ["user"] as const,
  profile: (username: string | null) => [...userKeys.all(), "profile", username] as const,
  collection: (username: string | null, filter: string) => [...userKeys.all(), "collection", username, { filter }] as const,
  stats: (username: string | null) => [...userKeys.all(), "stats", username] as const,
};

export function useUserCollection(username: string | null | undefined, filter: string = "All") {
  return useQuery({
    queryKey: userKeys.collection(username ?? null, filter),
    queryFn: async () => {
      const { data } = await api.get("/collection", { params: { username, status_filter: filter } });
      return data.data as CollectionEntry[];
    },
    enabled: !!username,
  });
}

export function useUserProfile(username: string | null | undefined) {
  return useQuery({
    queryKey: userKeys.profile(username ?? null),
    queryFn: async () => {
      const { data } = await api.get(`/profile/${username}`);
      return data;
    },
    enabled: !!username,
  });
}

export function useUserStats(username: string | null | undefined) {
  return useQuery({
    queryKey: userKeys.stats(username ?? null),
    queryFn: async () => {
      const { data } = await api.get(`/user/stats/${username}`);
      return data as UserStats;
    },
    enabled: !!username,
  });
}



const matchesEntry = (
  item: CollectionEntry,
  vars: { anime_id?: number; animeId?: number; anilist_id?: number | null; anilistId?: number | null; mal_id?: number | null; malId?: number | null }
): boolean => {
  const targetAnimeId = vars.anime_id ?? vars.animeId;
  if (targetAnimeId != null && item.anime_id === targetAnimeId) return true;
  const targetAl = vars.anilist_id ?? vars.anilistId;
  if (targetAl != null && item.anilist_id === targetAl) return true;
  const targetMal = vars.mal_id ?? vars.malId;
  if (targetMal != null && (item.mal_id === targetMal || item.idMal === targetMal)) return true;
  return false;
};

export function useSaveToCollection() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (data: Record<string, unknown> & { username: string }) => {
      const response = await api.post("/collection", data);
      return response.data;
    },
    onMutate: async (variables) => {
      await queryClient.cancelQueries({ queryKey: userKeys.all() });
      const snapshots = queryClient.getQueriesData<CollectionEntry[]>({
        queryKey: ["user", "collection", variables.username],
      });
      return { snapshots };
    },
    onError: (_err, _variables, context) => {
      context?.snapshots?.forEach(([queryKey, data]) => {
        queryClient.setQueryData(queryKey, data);
      });
    },
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey: userKeys.all() });
      queryClient.invalidateQueries({ queryKey: ["backlog"] });
    },
  });
}

export function useUpdateProgress() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (data: { username: string; anime_id?: number; anilist_id?: number | null; mal_id?: number | null; episode_progress: number; seasons_json?: string }) => {
      const response = await api.post("/collection/progress", data);
      return response.data;
    },
    onMutate: async (variables) => {
      await queryClient.cancelQueries({ queryKey: userKeys.all() });
      const snapshots = queryClient.getQueriesData<CollectionEntry[]>({
        queryKey: ["user", "collection", variables.username],
      });

      queryClient.setQueriesData<CollectionEntry[]>(
        { queryKey: ["user", "collection", variables.username] },
        (oldData) => {
          if (!oldData) return oldData;
          return oldData.map((item) =>
            matchesEntry(item, variables)
              ? { ...item, progress: variables.episode_progress }
              : item
          );
        }
      );

      return { snapshots };
    },
    onError: (_err, _variables, context) => {
      context?.snapshots?.forEach(([queryKey, data]) => {
        queryClient.setQueryData(queryKey, data);
      });
    },
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey: userKeys.all() });
      queryClient.invalidateQueries({ queryKey: ["backlog"] });
    },
  });
}

export function useUpdateScore() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (data: { username: string; anime_id?: number; anilist_id?: number | null; mal_id?: number | null; score: number }) => {
      const response = await api.post("/collection/score", data);
      return response.data;
    },
    onMutate: async (variables) => {
      await queryClient.cancelQueries({ queryKey: userKeys.all() });
      const snapshots = queryClient.getQueriesData<CollectionEntry[]>({
        queryKey: ["user", "collection", variables.username],
      });

      queryClient.setQueriesData<CollectionEntry[]>(
        { queryKey: ["user", "collection", variables.username] },
        (oldData) => {
          if (!oldData) return oldData;
          return oldData.map((item) =>
            matchesEntry(item, variables)
              ? { ...item, score: variables.score }
              : item
          );
        }
      );

      return { snapshots };
    },
    onError: (_err, _variables, context) => {
      context?.snapshots?.forEach(([queryKey, data]) => {
        queryClient.setQueryData(queryKey, data);
      });
    },
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey: userKeys.all() });
      queryClient.invalidateQueries({ queryKey: ["backlog"] });
    },
  });
}

export function useDeleteFromCollection() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ username, animeId, anilistId, malId }: { username: string; animeId: number; anilistId?: number | null; malId?: number | null }) => {
      await api.delete("/collection", {
        params: {
          username,
          anilist_id: anilistId ?? undefined,
          mal_id: malId ?? undefined,
          anime_id: anilistId == null && malId == null ? animeId : undefined,
        },
      });
    },
    onMutate: async (variables) => {
      await queryClient.cancelQueries({ queryKey: userKeys.all() });
      const snapshots = queryClient.getQueriesData<CollectionEntry[]>({
        queryKey: ["user", "collection", variables.username],
      });

      queryClient.setQueriesData<CollectionEntry[]>(
        { queryKey: ["user", "collection", variables.username] },
        (oldData) => {
          if (!oldData) return oldData;
          return oldData.filter((item) => !matchesEntry(item, variables));
        }
      );

      return { snapshots };
    },
    onError: (_err, _variables, context) => {
      context?.snapshots?.forEach(([queryKey, data]) => {
        queryClient.setQueryData(queryKey, data);
      });
    },
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey: userKeys.all() });
      queryClient.invalidateQueries({ queryKey: ["backlog"] });
    },
  });
}

export function useLogin() {
  return useMutation({
    mutationFn: async (credentials: Record<string, unknown>) => {
      const { data } = await api.post<{ username: string }>("/auth/login", credentials);
      return data;
    },
  });
}

export function useRegister() {
  return useMutation({
    mutationFn: async (credentials: Record<string, unknown>) => {
      const { data } = await api.post("/auth/register", credentials);
      return data;
    },
  });
}
