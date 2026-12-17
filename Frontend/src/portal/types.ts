export type Environment = "SANDBOX" | "PRODUCTION";

export interface Partner {
  id: string;
  company_name: string;
  registration_number: string;
  country: string;
  business_type: string;
  website: string | null;
  company_email: string;
  contact_name: string;
  contact_phone: string;
  business_address: string;
  status: "PENDING" | "ACTIVE" | "REJECTED" | "SUSPENDED";
  production_status: "NOT_REQUESTED" | "SUBMITTED" | "UNDER_REVIEW" | "APPROVED" | "REJECTED" | "SUSPENDED";
  plan: string;
  logo_url: string | null;
  created_at: string;
}

export interface Me {
  user: {
    id: string;
    email: string;
    full_name: string;
    role: string;
    role_name: string;
    permissions: string[];
    two_factor_enabled: boolean;
    mfa_verified: boolean;
  };
  partner: Partner;
  environments: Partial<Record<Environment, { status: string; organization_id: string }>>;
}

export interface Application {
  id: string;
  partner_id: string;
  status: "PENDING" | "APPROVED" | "REJECTED";
  use_case: string;
  estimated_monthly_volume: number;
  requested_services: string[];
  terms_version: string;
  submitted_at: string;
  reviewed_at: string | null;
  decision_note: string | null;
  partner_status?: string;
  partner?: Partner;
}

export interface Catalog {
  business_types: string[];
  verification_services: string[];
  roles: { code: string; name: string; description: string; permissions: string[] }[];
  permissions: Record<string, string>;
}

export interface EnvironmentInfo {
  environment: Environment;
  available: boolean;
  status: string;
  key_prefix: string;
  api_base_url: string;
  simulated: boolean;
  production_status: string | null;
  quota: { monthly_quota: number; daily_limit: number; requests_per_minute: number; allowed_services: string[] } | null;
}

export interface ActivityItem {
  type: string;
  action: string;
  label: string;
  actor: string | null;
  target: string | null;
  environment: string | null;
  at: string;
}

export interface Dashboard {
  environment: Environment;
  environment_ready: boolean;
  period_days: number;
  stats: {
    total_requests: number;
    successful_requests: number;
    failed_requests: number;
    test_verifications: number;
    successful_verifications: number;
    pending_requests: number;
    monthly_quota: number;
    monthly_used: number;
    remaining_monthly_quota: number;
    success_rate: number | null;
  };
  charts: {
    daily: { date: string; requests: number; successes: number; errors: number }[];
    weekly: { week_start: string; requests: number }[];
    monthly: { month: string; requests: number }[];
    verification_types: { type: string; requests: number }[];
    errors: { status_code: number; error_code: string; count: number }[];
  };
  recent_activity: ActivityItem[];
}

export interface Paged<T> {
  total: number;
  page: number;
  page_size: number;
  pages: number;
  items: T[];
}

export interface GoLiveCheck { code: string; label: string; required: boolean; value: number | null; passed: boolean }
export interface GoLiveReadiness { checks: GoLiveCheck[]; ready: boolean }
export type ProductionStatus = "NOT_REQUESTED" | "SUBMITTED" | "UNDER_REVIEW" | "APPROVED" | "REJECTED" | "SUSPENDED";
export interface GoLiveRequest {
  id: string;
  status: "SUBMITTED" | "UNDER_REVIEW" | "APPROVED" | "REJECTED" | "SUSPENDED";
  production_use_case: string;
  estimated_monthly_volume: number;
  integration_status: "IN_PROGRESS" | "COMPLETE";
  security_contact_name: string;
  security_contact_email: string;
  company_profile: { company_name?: string; country?: string; website?: string | null; production_website?: string | null };
  readiness: GoLiveReadiness;
  compliance: Record<string, boolean>;
  submitted_at: string;
  reviewed_at: string | null;
  decision_note: string | null;
  partner?: Partner;
}
export interface GoLiveOverview {
  production_status: ProductionStatus;
  readiness: GoLiveReadiness;
  can_submit: boolean;
  request: GoLiveRequest | null;
}
