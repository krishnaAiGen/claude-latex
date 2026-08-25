// Community group invites, in one place.
//
// Invite links rotate (a Discord invite can be revoked or expire; a WhatsApp
// group link is reset whenever an admin regenerates it), and they're referenced
// from the landing hero, the dashboard header, the first-run prompt and the
// workshop confirmation screen. Keeping them here means a new link is a
// one-line change rather than a hunt across four files.
//
// NOTE for whoever rotates these: make the Discord invite "never expire" with
// no max-uses in Server Settings → Invites, otherwise every entry point above
// silently starts sending people to an "Invite Invalid" page.

export interface CommunityLink {
  id: "whatsapp" | "discord";
  label: string;
  href: string;
  /** One line explaining what happens in that group, shown under the button. */
  blurb: string;
}

export const COMMUNITY_LINKS: CommunityLink[] = [
  {
    id: "whatsapp",
    label: "Join on WhatsApp",
    href: "https://chat.whatsapp.com/BUkWMLhH77WEc8gsoFZEST?mode=gi_t",
    blurb: "Workshop updates, announcements and quick questions.",
  },
  {
    id: "discord",
    label: "Join on Discord",
    href: "https://discord.gg/pb6SBQHAU",
    blurb: "Longer discussions, feature requests and help from the team.",
  },
];

/** localStorage key for the one-time post-signup prompt. Bump the suffix to
 *  re-show the prompt to everyone (e.g. when the community moves platform). */
export const COMMUNITY_PROMPT_KEY = "community_prompt_v1";
