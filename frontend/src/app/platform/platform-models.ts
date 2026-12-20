// Platform portal (Phase 8a) API shapes. Money is integer cents.
export type TenantStatus = 'trial' | 'active' | 'suspended' | 'cancelled';
export type LimitKind = 'locations' | 'devices' | 'staff';

export interface Usage { used: number; allowed: number | null; }
export interface TenantRow {
  id: string; name: string; slug: string; status: TenantStatus; plan_code: string; plan_name: string; created_at: string;
  owner_email: string | null; owner_name: string | null; usage: Record<LimitKind, Usage>; has_overrides: boolean;
  orders_30d: number; last_order_at: string | null; flags: string[]; beta_until: string | null;
}
export interface Overview {
  tenants: number; by_status: Record<string, number>; by_plan: Record<string, number>; attention: number;
  attention_tenants: TenantRow[]; beta: number; open_feedback: number;
}
export interface Limit { kind: LimitKind; label: string; used: number; allowed: number | null; }
export interface Override {
  id: string; kind: LimitKind | 'feature'; amount: number | null; feature: string | null; ends_on: string | null;
  reason: string; created_at: string; ended_at: string | null; active: boolean;
}
export interface AuditRow {
  id: string; created_at: string; actor_name: string; action: string; tenant_id: string | null; tenant_name?: string | null;
  reason: string | null; data: Record<string, unknown> | null; ip_address: string | null;
}
export interface TenantDetail {
  id: string; name: string; slug: string; status: TenantStatus; created_at: string; suspended_at: string | null;
  suspension_reason: string | null; timezone: string; owner: { name: string; email: string; is_active: boolean } | null;
  plan: { code: string; name: string; price_cents: number }; features: string[]; limits: Limit[];
  features_all: { code: string; label: string; included: boolean }[]; overrides: Override[];
  notes: { id: string; body: string; author_name: string; created_at: string }[];
  locations: { id: string; name: string; city: string | null; province: string; is_active: boolean }[];
  audit: AuditRow[] | null; over_limits?: Limit[]; beta_until: string | null; feedback: FeedbackRow[];
}
export interface Plan {
  code: string; name: string; description: string | null; price_cents: number; extra_location_price_cents: number;
  included_locations: number | null; max_locations: number | null; max_devices: number | null;
  devices_per_location: number | null; max_staff: number | null; features: string[]; sort_order: number; is_active: boolean;
  tenants: number;
}
export interface Feature { code: string; label: string; }
export interface StaffUser {
  id: string; email: string; name: string; role: 'owner' | 'support' | 'billing'; is_active: boolean; two_step: boolean;
  recovery_codes_left: number; last_login_at: string | null; created_at: string;
}

export type InviteStatus = 'pending' | 'used' | 'expired' | 'revoked';
export interface Invite {
  id: string; email: string | null; note: string | null; plan_code: string; free_until: string; expires_at: string;
  status: InviteStatus; created_at: string; created_by_name: string | null; used_at: string | null;
  used_tenant_id: string | null; used_tenant_name: string | null; revoked_at: string | null; revoke_reason: string | null;
  token?: string;
}
export interface FeedbackRow {
  id: string; tenant_id: string; tenant_name: string | null; author_name: string; page: string | null; app: 'admin' | 'pos';
  message: string; created_at: string; handled_at: string | null; handled_by_name: string | null;
}
export const INVITE_BADGE: Record<InviteStatus, string> = {
  pending: 'text-bg-info', used: 'text-bg-success', expired: 'text-bg-secondary', revoked: 'text-bg-danger',
};

export const STATUS_BADGE: Record<string, string> = {
  trial: 'text-bg-info', active: 'text-bg-success', suspended: 'text-bg-danger', cancelled: 'text-bg-secondary',
};
export const FLAG_TEXT: Record<string, string> = {
  at_locations_limit: 'At location limit', at_devices_limit: 'At device limit', at_staff_limit: 'At staff limit',
  over_limit: 'Over a limit', inactive: 'No orders in 14 days',
  beta_ending: 'Beta ends soon',
};
export const ROLE_TEXT: Record<string, string> = {
  owner: 'Owner (everything)', support: 'Support (view, notes)', billing: 'Billing (plans, overrides)',
};
export function limitText(allowed: number | null): string { return allowed === null ? 'Unlimited' : String(allowed); }
export function pct(used: number, allowed: number | null): number {
  return allowed === null || allowed === 0 ? 0 : Math.min(100, Math.round((used / allowed) * 100));
}
