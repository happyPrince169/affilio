import { CalendarCheck, FolderOpen, type LucideIcon, Package, Settings, Users } from "lucide-react";

/**
 * The menu follows the workflow (R2.1): what needs you today, then products, their videos, the
 * Pages they are posted to, and settings. `hidden` screens stay reachable from links and keep
 * their breadcrumb; `parent` is the menu item they belong to.
 */
export type NavSection = "main" | "hidden";

export interface NavItem {
  title: string;
  href: string;
  icon: LucideIcon;
  description: string;
  section: NavSection;
  /** Menu item highlighted while a hidden screen is open. */
  parent?: string;
}

export const mainNavigation: NavItem[] = [
  {
    title: "Today",
    href: "/today",
    icon: CalendarCheck,
    description: "What needs you, then the day's planned posts: check them and approve them all.",
    section: "main",
  },
  {
    title: "Products",
    href: "/products",
    icon: Package,
    description: "Products with their affiliate links, next step and sample purchases.",
    section: "main",
  },
  {
    title: "Videos",
    href: "/content",
    icon: FolderOpen,
    description: "Upload finished videos and pick the product each one shows.",
    section: "main",
  },
  {
    title: "Pages",
    href: "/accounts",
    icon: Users,
    description: "Facebook Pages: connection, autopilot, posts per day, caption template.",
    section: "main",
  },
  {
    title: "Settings",
    href: "/settings",
    icon: Settings,
    description: "Automation, organization, team members and your password.",
    section: "main",
  },
  {
    title: "Purchases",
    href: "/purchases",
    icon: Package,
    description: "Sample purchase requests, orders and deliveries.",
    section: "hidden",
    parent: "/products",
  },
  {
    title: "Upload videos",
    href: "/uploads",
    icon: FolderOpen,
    description: "Upload finished videos; resumable, many files at once.",
    section: "hidden",
    parent: "/content",
  },
  {
    title: "Studio",
    href: "/studio",
    icon: FolderOpen,
    description: "Raw footage as a searchable shot library.",
    section: "hidden",
    parent: "/content",
  },
  {
    title: "Reup",
    href: "/reup",
    icon: FolderOpen,
    description: "Import source videos and find them again.",
    section: "hidden",
    parent: "/content",
  },
  {
    title: "Publishing",
    href: "/distribution",
    icon: CalendarCheck,
    description: "Advanced: publications, queue, calendar and link tasks.",
    section: "hidden",
    parent: "/today",
  },
  {
    title: "Campaigns",
    href: "/distribution/campaigns",
    icon: CalendarCheck,
    description: "Weekly campaigns autopilot creates.",
    section: "hidden",
    parent: "/today",
  },
];

/** The item for a path: the one whose href is the longest matching prefix. */
export function findNavItem(pathname: string): NavItem | undefined {
  let best: NavItem | undefined;
  for (const item of mainNavigation) {
    const matches =
      pathname === item.href ||
      pathname.startsWith(item.href.endsWith("/") ? item.href : `${item.href}/`);
    if (matches && (!best || item.href.length > best.href.length)) best = item;
  }
  return best;
}

/** The menu item to highlight for a path (a hidden screen highlights its parent). */
export function activeMenuHref(pathname: string): string | undefined {
  const item = findNavItem(pathname);
  return item?.parent ?? item?.href;
}

export function navSection(section: NavSection): NavItem[] {
  return mainNavigation.filter((item) => item.section === section);
}
