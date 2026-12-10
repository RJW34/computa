import type { Profile } from '@/lib/types';

export const PROFILE_CATEGORY_ORDER: Record<string, number> = {
  Desktop: 0,
  Gaming: 1,
  Fighting: 2,
  Shooters: 3,
  RPGs: 4,
  Other: 5,
};

export interface ProfileGroup {
  id: string;
  name: string;
  category: string;
  rank: number;
  profiles: Profile[];
}

export function buildProfileGroups(profiles: Profile[]): ProfileGroup[] {
  const groups = new Map<string, ProfileGroup>();

  profiles
    .filter((profile) => profile.tray_visible !== false)
    .forEach((profile) => {
      const groupId = profile.tray_group || profile.id;
      const group = groups.get(groupId) ?? {
        id: groupId,
        name: profile.tray_group_name || profile.display_name,
        category: profile.tray_category || 'Other',
        rank: profile.tray_rank ?? 100,
        profiles: [],
      };

      group.rank = Math.min(group.rank, profile.tray_rank ?? 100);
      group.profiles.push(profile);
      groups.set(groupId, group);
    });

  return Array.from(groups.values())
    .map((group) => ({
      ...group,
      profiles: group.profiles.sort(
        (a, b) =>
          (a.tray_rank ?? 100) - (b.tray_rank ?? 100) ||
          (a.tray_variant || a.display_name).localeCompare(b.tray_variant || b.display_name)
      ),
    }))
    .sort(
      (a, b) =>
        (PROFILE_CATEGORY_ORDER[a.category] ?? 99) -
          (PROFILE_CATEGORY_ORDER[b.category] ?? 99) ||
        a.rank - b.rank ||
        a.name.localeCompare(b.name)
    );
}
