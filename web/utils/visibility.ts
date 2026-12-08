// What a customer sees (#818): the answer of /api/v1/tenants/<name>/visibility.
import type { components } from "~/api/api.schema";

export type TenantVisibility = components["schemas"]["TenantVisibility"];

// More sites than this: a search box above them.
export const SITE_SEARCH_FROM = 8;

/** "All sites · Router, Firewall", "3 of 12 sites · all devices". */
export function visibilitySummary(visibility: TenantVisibility): string {
  const known = visibility.sites.filter((site) => site.known).length;
  const chosen = visibility.sites.filter((site) => site.chosen).length;
  const sites = visibility.all_sites
    ? "All sites"
    : `${chosen} of ${known} site${known === 1 ? "" : "s"}`;
  const roles = visibility.all_roles
    ? "all devices"
    : visibility.roles
        .filter((role) => role.chosen)
        .map((role) => role.role)
        .join(", ");
  return `${sites} · ${roles}`;
}
