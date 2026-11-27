import {
  AlertTriangle,
  Bot,
  CalendarCheck,
  ChartColumn,
  Clapperboard,
  ClipboardList,
  FolderOpen,
  LayoutDashboard,
  type LucideIcon,
  Megaphone,
  Package,
  Send,
  Settings,
  ShoppingCart,
  Upload,
  Users,
} from "lucide-react";

export type MilestoneId = "M0" | "M1" | "M2" | "M3" | "M4" | "M5";

/**
 * Where an item appears (R1.4). `daily` is the work done every day; `more` is everything else,
 * one click away; `hidden` areas keep their pages and breadcrumbs but stay out of the menu
 * until they do something.
 */
export type NavSection = "daily" | "more" | "hidden";

export interface NavItem {
  title: string;
  href: string;
  icon: LucideIcon;
  description: string;
  section: NavSection;
  /** Milestone in which this area becomes functional. */
  milestone: MilestoneId;
  /** True once the area is implemented; planned areas render a placeholder. */
  available: boolean;
}

export const mainNavigation: NavItem[] = [
  {
    title: "Today",
    href: "/today",
    icon: CalendarCheck,
    description: "The day's planned posts: check them and approve them all at once.",
    section: "daily",
    milestone: "M3",
    available: true,
  },
  {
    title: "Exceptions",
    href: "/exceptions",
    icon: AlertTriangle,
    description: "Everything that needs a person, most urgent first.",
    section: "daily",
    milestone: "M3",
    available: true,
  },
  {
    title: "Products",
    href: "/products",
    icon: Package,
    description: "Products from AffiScout with their affiliate links and videos.",
    section: "daily",
    milestone: "M2",
    available: true,
  },
  {
    title: "Videos",
    href: "/content",
    icon: FolderOpen,
    description: "Finished videos and footage; pick the product each video shows.",
    section: "daily",
    milestone: "M1",
    available: true,
  },
  {
    title: "Pages",
    href: "/accounts",
    icon: Users,
    description: "Facebook Pages: connection, autopilot, posts per day, caption template.",
    section: "daily",
    milestone: "M3",
    available: true,
  },
  {
    title: "Purchases",
    href: "/purchases",
    icon: ShoppingCart,
    description: "Sample purchase requests, orders, deliveries and received units.",
    section: "daily",
    milestone: "M2",
    available: true,
  },
  {
    title: "Campaigns",
    href: "/distribution/campaigns",
    icon: Megaphone,
    description: "Campaigns, including the weekly ones autopilot creates.",
    section: "daily",
    milestone: "M3",
    available: true,
  },
  {
    title: "Distribution",
    href: "/distribution",
    icon: Send,
    description: "Advanced: composer, calendar, publishing queue, link tasks and links.",
    section: "more",
    milestone: "M3",
    available: true,
  },
  {
    title: "Uploads",
    href: "/uploads",
    icon: Upload,
    description: "Submit finished videos for review; resumable, many files at once.",
    section: "more",
    milestone: "M3",
    available: true,
  },
  {
    title: "Production",
    href: "/production",
    icon: Clapperboard,
    description: "Filming and editing jobs with optional product and video associations.",
    section: "more",
    milestone: "M2",
    available: true,
  },
  {
    title: "Production report",
    href: "/reports/production",
    icon: ClipboardList,
    description: "Submitted, reviewed and approved videos per owner, editor and period.",
    section: "more",
    milestone: "M3",
    available: true,
  },
  {
    title: "Overview",
    href: "/overview",
    icon: LayoutDashboard,
    description: "System status, counters and milestone progress.",
    section: "more",
    milestone: "M0",
    available: true,
  },
  {
    title: "Settings",
    href: "/settings",
    icon: Settings,
    description: "Organization timezone, team members and roles, your password.",
    section: "more",
    milestone: "M3",
    available: true,
  },
  {
    title: "Analytics",
    href: "/analytics",
    icon: ChartColumn,
    description: "Affiliate performance, revenue, and commission insights.",
    section: "hidden",
    milestone: "M4",
    available: false,
  },
  {
    title: "AI Assistant",
    href: "/assistant",
    icon: Bot,
    description: "Claude-powered content planning and optimization.",
    section: "hidden",
    milestone: "M5",
    available: false,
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

export function navSection(section: NavSection): NavItem[] {
  return mainNavigation.filter((item) => item.section === section);
}
