/** Social account registry (M3A). Mirrors `apps/api/src/affilio/modules/accounts/schemas.py`. */

import type {
  ConnectionProvider,
  ConnectionStatus,
  CredentialKind,
  CredentialStatus,
  MetaProviderMode,
  OAuthAttemptStatus,
  PermissionStatus,
  Platform,
  SocialAccountSource,
  SocialAccountStatus,
  SocialAccountType,
} from "./domain";

export interface SocialAccount {
  id: string;
  platform: Platform;
  account_type: SocialAccountType;
  display_name: string;
  handle: string | null;
  external_account_id: string | null;
  profile_url: string | null;
  status: SocialAccountStatus;
  source: SocialAccountSource;
  /** True only after an OAuth authorization succeeded (M3B). Manual records are always false. */
  is_verified: boolean;
  connection_label: string;
  capabilities: Record<string, unknown>;
  notes: string | null;
  registered_by: string | null;
  created_at: string;
  updated_at: string;
  // --- connection facts (M3B.1A); never a token ---
  connection_id: string | null;
  connected_at: string | null;
  last_verified_at: string | null;
  disconnect_reason: string | null;
  page_tasks: string[] | null;
  /** D2.1: this Page's defaults for affiliate-link delivery. */
  link_placement: "caption" | "first_comment" | "both";
  pin_if_supported: boolean;
  /** True when the connection came from the mock provider: never a real Facebook Page. */
  is_mock: boolean;
  can_publish: boolean;
  permission_status: PermissionStatus;
  /** R1 autopilot. Off by default; admins switch it on per Page. */
  autopilot_enabled: boolean;
  /** Publish planned posts without the daily review (requires autopilot). */
  auto_approve: boolean;
  daily_post_limit: number;
  posting_window_start_hour: number;
  posting_window_end_hour: number;
  /** How many products an Autopilot post carries. 0: only the video's own products. */
  products_per_post: number;
  /** The product categories Autopilot takes them from; empty: any product. */
  product_category_ids: string[];
  /** The Page's videos are made with AI: its Reels are published asking for Facebook's AI label. */
  ai_content: boolean;
  caption_template: string | null;
  /** R1.8: caption for videos posted without an affiliate link (null = the video's title). */
  no_link_caption_template: string | null;
  /** How the Page speaks, for AI captions. */
  caption_voice: string | null;
  /** D2.2B.1: comment automation, independent of publishing. */
  can_comment: boolean;
  comment_permission_status: CommentPermissionStatus;
  missing_comment_scopes: string[];
}

/** Why automation may or may not comment as this Page. Never affects publishing. */
export type CommentPermissionStatus =
  "ok" | "not_connected" | "unknown" | "missing_comment_scopes" | "missing_moderate_task";

export interface SocialAccountCreate {
  platform?: Platform;
  account_type?: SocialAccountType;
  display_name: string;
  handle?: string | null;
  external_account_id?: string | null;
  profile_url?: string | null;
  notes?: string | null;
}

export interface SocialAccountUpdate {
  display_name?: string;
  handle?: string | null;
  external_account_id?: string | null;
  profile_url?: string | null;
  notes?: string | null;
  link_placement?: "caption" | "first_comment" | "both";
  pin_if_supported?: boolean;
  autopilot_enabled?: boolean;
  auto_approve?: boolean;
  daily_post_limit?: number;
  posting_window_start_hour?: number;
  posting_window_end_hour?: number;
  products_per_post?: number;
  product_category_ids?: string[];
  ai_content?: boolean;
  caption_template?: string | null;
  no_link_caption_template?: string | null;
  caption_voice?: string | null;
}

export interface SocialAccountStatusChange {
  status: "disabled" | "disconnected";
  note?: string | null;
}

// ---------------------------------------------------------------- connections (M3B.1A)

/** Mirrors `ConnectionConfigResponse`: booleans and setting *names* only, never values. */
export interface ConnectionConfig {
  provider: ConnectionProvider;
  mode: MetaProviderMode;
  configured: boolean;
  vault_ready: boolean;
  missing: string[];
  scopes: string[];
  mock_scenarios: string[];
  graph_api_version: string;
  /** With Login for Business the Meta configuration decides the permissions, not `scopes`. */
  login_mode: "standard" | "login_for_business";
  publishing_scopes: string[];
  comment_scopes: string[];
  comment_scopes_requested_on_login: boolean;
}

export interface ConnectStartRequest {
  mock_scenario?: string | null;
}

export interface ConnectStartResponse {
  authorize_url: string;
  state_expires_at: string;
  mode: MetaProviderMode;
  mock_scenario: string | null;
}

export interface PlatformConnection {
  id: string;
  provider: ConnectionProvider;
  external_user_id: string;
  external_user_name: string | null;
  status: ConnectionStatus;
  granted_scopes: string[];
  /** Missing for publishing. */
  missing_scopes: string[];
  /** Missing for comment automation only; optional, never blocks publishing. */
  missing_comment_scopes: string[];
  token_expires_at: string | null;
  data_access_expires_at: string | null;
  is_mock: boolean;
  connected_by_label: string;
  connected_at: string;
  last_checked_at: string | null;
  last_error: string | null;
  page_count: number;
  linked_account_count: number;
  created_at: string;
  updated_at: string;
}

export interface DiscoveredPage {
  id: string;
  name: string;
  category: string | null;
  tasks: string[];
  has_publish_task: boolean;
  can_publish: boolean;
  has_moderate_task: boolean;
  can_comment: boolean;
  linked_account_id: string | null;
  linked_status: string | null;
  linked_source: string | null;
  linked_connected: boolean;
}

export interface LinkPagesRequest {
  page_ids: string[];
}

export interface DisconnectRequest {
  reason?: string | null;
}

/** Stored credential metadata. The ciphertext and the plaintext are never exposed. */
export interface CredentialSummary {
  id: string;
  kind: CredentialKind;
  version: number;
  status: CredentialStatus;
  key_id: string;
  scopes: string[];
  page_tasks: string[] | null;
  issued_at: string;
  expires_at: string | null;
  data_access_expires_at: string | null;
  last_validated_at: string | null;
  last_used_at: string | null;
  invalidated_reason: string | null;
  is_mock: boolean;
  created_by_label: string;
}

export interface OAuthAttempt {
  id: string;
  status: OAuthAttemptStatus;
  error: string | null;
  mock_scenario: string | null;
  connection_id: string | null;
  created_at: string;
  expires_at: string;
  consumed_at: string | null;
}

export type MockActionName =
  "revoke_page_token" | "revoke_user_token" | "outage_on" | "outage_off" | "reset";

export interface MockActionRequest {
  action: MockActionName;
  account_id?: string | null;
  connection_id?: string | null;
}

export interface MockActionResponse {
  action: string;
  outage: boolean;
  revoked_tokens: number;
}
