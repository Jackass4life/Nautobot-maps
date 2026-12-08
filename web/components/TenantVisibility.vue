<!-- What a customer sees (#818): of the tenant's sites, those chosen, and of the
     devices there, those of the chosen roles; nothing chosen is all, new ones too.
     Their status page and alarm mails follow it.  A summary line; "What they see…"
     opens the editor (status:links:manage), saved as one choice. -->
<script setup lang="ts">
import { errorMessage } from "~/utils/format";
import { SITE_SEARCH_FROM, visibilitySummary, type TenantVisibility } from "~/utils/visibility";

const props = defineProps<{ tenant: string }>();
const { can } = useCan();
const manage = computed(() => can("status:links:manage"));

const current = shallowRef<TenantVisibility | null>(null);
const loadError = ref("");
const editing = ref(false);
const allSites = ref(true);
const allRoles = ref(true);
const sites = ref<string[]>([]);
const roles = ref<string[]>([]);
const query = ref("");
const busy = ref(false);
const error = ref("");
const saved = ref("");

const summary = computed(() => (current.value ? visibilitySummary(current.value) : ""));
const shownSites = computed(() => {
  const wanted = query.value.trim().toLowerCase();
  const all = current.value?.sites ?? [];
  if (!wanted) return all;
  return all.filter((site) => `${site.name} ${site.path}`.toLowerCase().includes(wanted));
});
// "Not all" with nothing ticked would save as all: say so instead.
const incomplete = computed(
  () => (!allSites.value && !sites.value.length) || (!allRoles.value && !roles.value.length),
);

async function load() {
  try {
    current.value = (await unwrap(
      useNuxtApp().$api.GET("/api/v1/tenants/{tenant}/visibility", {
        params: { path: { tenant: props.tenant } },
        cache: "no-store",
      }),
    )) as TenantVisibility;
    loadError.value = "";
  } catch (err) {
    loadError.value = `Could not read what they see: ${errorMessage(err)}`;
  }
}
onMounted(load);

function startEditing() {
  const now = current.value;
  if (!now) return;
  allSites.value = now.all_sites;
  allRoles.value = now.all_roles;
  sites.value = now.sites.filter((site) => site.chosen).map((site) => site.id);
  roles.value = now.roles.filter((role) => role.chosen).map((role) => role.role);
  query.value = error.value = saved.value = "";
  editing.value = true;
}

function toggle(list: string[], value: string, on: boolean): string[] {
  return on ? [...new Set([...list, value])] : list.filter((item) => item !== value);
}

async function save() {
  if (incomplete.value) return;
  busy.value = true;
  error.value = "";
  try {
    current.value = (await unwrap(
      useNuxtApp().$api.PUT("/api/v1/tenants/{tenant}/visibility", {
        params: { path: { tenant: props.tenant } },
        body: {
          sites: allSites.value ? [] : sites.value,
          roles: allRoles.value ? [] : roles.value,
        },
      }),
    )) as TenantVisibility;
    editing.value = false;
    saved.value = "Saved: their status page and mails follow it within a minute.";
  } catch (err) {
    error.value = errorMessage(err);
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <div class="tenant-visibility space-y-2 text-sm">
    <p v-if="loadError" class="visibility-error text-error">{{ loadError }}</p>
    <div v-else class="flex flex-wrap items-center gap-2">
      <span class="text-muted">They see:</span>
      <span class="visibility-summary text-highlighted">{{ summary || "Loading…" }}</span>
      <UButton
        v-if="manage && current && !editing"
        class="visibility-edit"
        size="xs"
        color="neutral"
        variant="outline"
        icon="i-lucide-sliders-horizontal"
        :aria-label="`Choose what ${tenant} sees`"
        @click="startEditing"
        >What they see…</UButton
      >
    </div>
    <p v-if="saved" class="visibility-saved text-xs text-muted" role="status">{{ saved }}</p>

    <form
      v-if="editing && current"
      class="visibility-form space-y-3 rounded-md border border-default p-3"
      :aria-label="`What ${tenant} sees`"
      @submit.prevent="save"
    >
      <p class="text-xs text-muted"
        >Their status page and alarm mails show only these. A mail goes out only when their own
        sites and devices change.</p
      >

      <fieldset class="space-y-1">
        <legend class="font-medium text-highlighted">Sites</legend>
        <UCheckbox
          v-model="allSites"
          class="visibility-all-sites"
          :label="`All sites (${current.sites.filter((s) => s.known).length}), new ones too`"
        />
        <template v-if="!allSites">
          <UInput
            v-if="current.sites.length > SITE_SEARCH_FROM"
            v-model="query"
            class="visibility-site-search w-full"
            size="sm"
            type="search"
            icon="i-lucide-search"
            placeholder="Search sites"
            aria-label="Search sites"
            autocomplete="off"
          />
          <div class="visibility-sites max-h-48 space-y-1 overflow-y-auto pl-1">
            <UCheckbox
              v-for="site in shownSites"
              :key="site.id"
              :model-value="sites.includes(site.id)"
              :label="site.known ? site.name : `${site.id} (no longer theirs)`"
              :description="site.path || undefined"
              @update:model-value="sites = toggle(sites, site.id, $event === true)"
            />
          </div>
          <p class="text-xs text-muted"
            >A site that becomes theirs later isn't shown until added.</p
          >
        </template>
      </fieldset>

      <fieldset class="space-y-1">
        <legend class="font-medium text-highlighted">Devices</legend>
        <UCheckbox v-model="allRoles" class="visibility-all-roles" label="All monitored devices" />
        <div v-if="!allRoles" class="visibility-roles max-h-48 space-y-1 overflow-y-auto pl-1">
          <UCheckbox
            v-for="role in current.roles"
            :key="role.role"
            :model-value="roles.some((r) => r.toLowerCase() === role.role.toLowerCase())"
            :label="
              role.known ? `${role.role} (${role.devices})` : `${role.role} (none at their sites)`
            "
            @update:model-value="roles = toggle(roles, role.role, $event === true)"
          />
          <p v-if="!current.roles.length" class="text-muted"
            >No monitored devices at their sites.</p
          >
        </div>
      </fieldset>

      <p v-if="incomplete" class="visibility-incomplete text-xs text-warning" role="alert"
        >Tick at least one, or choose "All".</p
      >
      <p v-if="error" class="visibility-save-error text-error" role="alert">{{ error }}</p>
      <div class="flex gap-2">
        <UButton
          class="visibility-save"
          type="submit"
          size="sm"
          :loading="busy"
          :disabled="busy || incomplete"
          >Save</UButton
        >
        <UButton size="sm" color="neutral" variant="outline" @click="editing = false"
          >Cancel</UButton
        >
      </div>
    </form>
  </div>
</template>
