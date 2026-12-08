<!-- The Admin page's customer views (#818): every tenant with a status link, and
     what its status page and alarm mails show (sites, device roles), each opening
     the same editor as Share…. -->
<script setup lang="ts">
import { errorMessage } from "~/utils/format";

type Link = { tenant: string; status_link: string; created_at: string };

const links = shallowRef<Link[]>([]);
const loaded = ref(false);
const error = ref("");

onMounted(async () => {
  try {
    const answer = (await unwrap(
      useNuxtApp().$api.GET("/api/v1/status-links", { cache: "no-store" }),
    )) as { links: Link[] };
    links.value = answer.links;
  } catch (err) {
    error.value = `Could not load the customers' links: ${errorMessage(err)}`;
  } finally {
    loaded.value = true;
  }
});
</script>

<template>
  <section id="admin-customer-views" class="overflow-hidden rounded-lg border border-default">
    <div class="flex flex-wrap items-center gap-3 bg-elevated/50 px-4 py-3">
      <h2 class="flex items-center gap-2 font-semibold text-highlighted">
        Customer views
        <UBadge color="neutral" variant="subtle" size="sm">{{
          links.length.toLocaleString("en")
        }}</UBadge>
        <HelpTip
          text="What each customer's status page and alarm mails show: of the sites whose tenant they are in Nautobot, all or those chosen, and of the devices there, all or those of the chosen roles. Customers without a link yet: Share… on Customers or Availability."
        />
      </h2>
    </div>
    <p v-if="!loaded" class="border-t border-default px-4 py-3 text-sm text-muted">Loading…</p>
    <p v-else-if="error" class="border-t border-default px-4 py-3 text-sm text-error">{{
      error
    }}</p>
    <p v-else-if="!links.length" class="border-t border-default px-4 py-3 text-sm text-muted"
      >No customer has a status link yet: make one with Share… on Customers or Availability.</p
    >
    <ul v-else class="divide-y divide-default border-t border-default">
      <li v-for="link in links" :key="link.tenant" class="customer-view space-y-1 px-4 py-3">
        <p class="font-medium text-highlighted">{{ link.tenant }}</p>
        <TenantVisibility :tenant="link.tenant" />
      </li>
    </ul>
  </section>
</template>
