export type BuiltInRole = "admin" | "manager" | "cashier" | "waiter" | "kitchen" | "storekeeper";
/** A key of the roles table: the built-in ones, or a role an admin added on Roles & Permissions. */
export type Role = BuiltInRole | (string & {});
export type OrderType = "dine_in" | "takeaway" | "delivery";

export interface User {
  id: number;
  username: string;
  full_name: string;
  role: Role;
  is_active: boolean;
  hourly_rate: number;
  created_at: string;
  /** only on the signed-in user (/auth/me and login) */
  role_name?: string;
  permissions?: string[];
}

export interface AppSettings {
  restaurant_name: string;
  address: string;
  phone: string;
  currency: string;
  tax_rate: number;
  service_charge_rate: number;
  default_delivery_fee: number;
  receipt_footer: string;
  inventory_mode: "issue" | "recipe";
  recipe_stock_location: "kitchen" | "store";
  require_open_shift: boolean;
  blind_close: boolean;
  shift_variance_tolerance: number;
  clock_in_early_minutes: number;
  late_grace_minutes: number;
  require_schedule_for_clock_in: boolean;
  require_clock_in_for_till: boolean;
  weekly_overtime_hours: number;
  insights_enabled: boolean;
  insights_time: string;
  loss_scan_enabled: boolean;
  loss_scan_time: string;
  variance_alert_pct: number;
  kitchen_delay_minutes: number;
  staffing_orders_per_person: number;
  online_ordering_enabled: boolean;
  online_ordering_takeaway: boolean;
  online_ordering_delivery: boolean;
  opening_hours: string;
}

export interface RecipeLine {
  inventory_item_id: number;
  item_name: string;
  unit_name: string;
  quantity: number;
  unit_cost: number;
  line_cost: number;
  is_active: boolean;
}

export interface Recipe {
  menu_item_id: number;
  menu_item_name: string;
  price: number;
  recipe_cost: number;
  food_cost_pct: number | null;
  lines: RecipeLine[];
}

export interface RecipeSummary {
  menu_item_id: number;
  line_count: number;
  recipe_cost: number;
  food_cost_pct: number | null;
}

export interface MenuCategory {
  id: number;
  name: string;
  sort_order: number;
  is_active: boolean;
  item_count: number;
}

export interface MenuItem {
  id: number;
  category_id: number;
  category_name: string;
  name: string;
  code: string | null;
  description: string;
  price: number;
  cost_price: number;
  is_available: boolean;
  is_active: boolean;
  available_dine_in: boolean;
  available_takeaway: boolean;
  available_delivery: boolean;
  /** Modifier groups offered with this item, in display order. */
  modifier_group_ids: number[];
}

export interface ModifierOption {
  id: number;
  name: string;
  /** Up-charge per portion. */
  price: number;
  inventory_item_id: number | null;
  inventory_item_name: string | null;
  stock_qty: number;
  is_default: boolean;
  is_available: boolean;
  sort_order: number;
}

export interface ModifierGroup {
  id: number;
  name: string;
  min_select: number;
  /** 0 = no upper limit. */
  max_select: number;
  sort_order: number;
  is_active: boolean;
  item_count: number;
  options: ModifierOption[];
}

export interface OrderItemModifier {
  id: number;
  option_id: number | null;
  group_name: string;
  option_name: string;
  price: number;
}

export interface Area {
  id: number;
  name: string;
}

export interface DiningTable {
  id: number;
  name: string;
  area_id: number | null;
  area_name: string | null;
  capacity: number;
  status: "available" | "occupied" | "reserved" | "cleaning";
  is_active: boolean;
  open_order_id: number | null;
  open_order_no: string | null;
  open_order_total: number | null;
  open_since: string | null;
  next_reservation_id?: number | null;
  next_reservation_at?: string | null;
  next_reservation_name?: string | null;
  next_reservation_party?: number | null;
}

export interface Customer {
  id: number;
  name: string;
  phone: string;
  email: string;
  address: string;
  notes: string;
  created_at: string;
  order_count: number;
  total_spent: number;
}

export interface OrderItem {
  id: number;
  menu_item_id: number;
  name: string;
  category_name: string;
  quantity: number;
  unit_price: number;
  line_total: number;
  notes: string;
  status: "new" | "sent" | "preparing" | "ready" | "served" | "cancelled";
  kot_no: number | null;
  sent_at: string | null;
  cancel_reason: string;
  created_at: string;
  /** Per-portion up-charge of the chosen modifiers (already in unit_price). */
  modifier_total: number;
  modifiers: OrderItemModifier[];
}

export interface Payment {
  id: number;
  method: "cash" | "card" | "online";
  amount: number;
  reference: string;
  created_at: string;
  shift_id: number | null;
}

export interface Order {
  id: number;
  order_no: string;
  order_type: OrderType;
  status: "open" | "completed" | "cancelled";
  table_id: number | null;
  table_name: string | null;
  customer_id: number | null;
  customer_name: string;
  customer_phone: string;
  delivery_address: string;
  guests: number;
  notes: string;
  delivery_status: "pending" | "dispatched" | "delivered" | null;
  rider_name: string;
  subtotal: number;
  discount_type: "amount" | "percent";
  discount_value: number;
  discount_amount: number;
  service_charge: number;
  tax_amount: number;
  delivery_fee: number;
  total: number;
  paid_amount: number;
  balance_due: number;
  cancel_reason: string;
  created_by_name: string | null;
  created_at: string;
  completed_at: string | null;
  items: OrderItem[];
  payments: Payment[];
}

export interface OrderListItem {
  id: number;
  order_no: string;
  order_type: OrderType;
  status: Order["status"];
  table_name: string | null;
  customer_name: string;
  customer_phone: string;
  delivery_address: string;
  delivery_status: Order["delivery_status"];
  rider_name: string;
  total: number;
  paid_amount: number;
  item_count: number;
  created_by_name: string | null;
  created_at: string;
  completed_at: string | null;
}

export interface KitchenTicket {
  order_id: number;
  order_no: string;
  order_type: OrderType;
  table_name: string | null;
  customer_name: string;
  kot_no: number;
  sent_at: string | null;
  notes: string;
  items: OrderItem[];
}

export interface Unit {
  id: number;
  name: string;
  abbreviation: string;
}

export interface Named {
  id: number;
  name: string;
}

export interface InventoryItem {
  id: number;
  name: string;
  sku: string | null;
  category_id: number | null;
  category_name: string | null;
  unit_id: number;
  unit_name: string;
  reorder_level: number;
  store_qty: number;
  kitchen_qty: number;
  avg_cost: number;
  last_purchase_price: number;
  stock_value: number;
  is_low: boolean;
  is_active: boolean;
}

export interface Supplier {
  id: number;
  name: string;
  contact_person: string;
  phone: string;
  email: string;
  address: string;
  is_active: boolean;
  total_purchases: number;
  balance_due: number;
}

export interface Line {
  id: number;
  item_id: number;
  item_name: string;
  unit_name: string;
  quantity: number;
  unit_cost: number;
  line_total: number;
}

export interface Purchase {
  id: number;
  purchase_no: string;
  supplier_id: number;
  supplier_name: string;
  purchase_date: string;
  invoice_no: string;
  notes: string;
  total: number;
  paid_amount: number;
  status: "received" | "cancelled";
  purchase_order_id: number | null;
  purchase_order_no: string | null;
  created_by_name: string | null;
  created_at: string;
  items: PurchaseLine[];
}

export type ReceiptFlag = "short" | "rejected" | "price_up" | "price_down";

export interface PurchaseLine extends Line {
  po_item_id: number | null;
  expected_qty: number | null;
  rejected_qty: number;
  reject_reason: string;
  flags: ReceiptFlag[];
}

export type POStatus = "draft" | "approved" | "sent" | "partially_received" | "received" | "closed" | "cancelled";

export interface PurchaseOrderLine {
  id: number;
  item_id: number;
  item_name: string;
  unit_name: string;
  quantity: number;
  unit_cost: number;
  line_total: number;
  received_qty: number;
  rejected_qty: number;
  remaining_qty: number;
}

export interface POReceipt {
  id: number;
  purchase_no: string;
  purchase_date: string;
  invoice_no: string;
  total: number;
  status: "received" | "cancelled";
  has_exceptions: boolean;
}

export interface PurchaseOrder {
  id: number;
  po_no: string;
  supplier_id: number;
  supplier_name: string;
  supplier_phone: string;
  supplier_address: string;
  order_date: string;
  expected_date: string | null;
  status: POStatus;
  source: "manual" | "reorder" | "agent";
  notes: string;
  total: number;
  received_value: number;
  created_by_name: string | null;
  approved_by_name: string | null;
  approved_at: string | null;
  sent_at: string | null;
  closed_at: string | null;
  created_at: string;
  items: PurchaseOrderLine[];
  receipts: POReceipt[];
}

export interface ReorderSuggestion {
  item_id: number;
  item_name: string;
  unit_name: string;
  store_qty: number;
  kitchen_qty: number;
  reorder_level: number;
  on_order: number;
  suggested_qty: number;
  last_purchase_price: number;
  est_cost: number;
  last_supplier_id: number | null;
  last_supplier_name: string | null;
}

export interface StockIssue {
  id: number;
  issue_no: string;
  issue_date: string;
  issued_to: string;
  notes: string;
  total_value: number;
  created_by_name: string | null;
  created_at: string;
  items: Line[];
}

export interface Adjustment {
  id: number;
  adjustment_date: string;
  item_id: number;
  item_name: string;
  unit_name: string;
  location: "store" | "kitchen";
  reason: string;
  quantity: number;
  unit_cost: number;
  value: number;
  notes: string;
  created_by_name: string | null;
  created_at: string;
}

export interface Movement {
  id: number;
  item_id: number;
  item_name: string;
  unit_name: string;
  location: string;
  movement_type: string;
  quantity: number;
  unit_cost: number;
  balance_after: number;
  ref_type: string;
  ref_id: number | null;
  ref_no: string;
  movement_date: string;
  notes: string;
  created_at: string;
}

export interface Expense {
  id: number;
  expense_date: string;
  category_id: number;
  category_name: string;
  amount: number;
  paid_to: string;
  payment_method: string;
  notes: string;
  created_at: string;
}

export interface ReportMeta {
  key: string;
  title: string;
  group: string;
  description: string;
  uses_dates: boolean;
}

export interface ReportColumn {
  key: string;
  label: string;
  type: "text" | "number" | "money" | "percent" | "date" | "datetime" | "qty" | "status";
  total?: boolean;
}

export interface ReportResult extends ReportMeta {
  date_from: string;
  date_to: string;
  columns: ReportColumn[];
  rows: Record<string, string | number | null>[];
  totals: Record<string, number> | null;
  chart: { type: "bar" | "line" | "pie"; x: string; y: string[]; limit?: number; aggregate?: boolean } | null;
}

// --------------------------------------------------------------------------- cash shifts

export type ShiftStatus = "open" | "closed" | "reviewed";
export type CashMovementType = "pay_in" | "pay_out" | "drop" | "refund";

export interface CashMovement {
  id: number;
  movement_type: CashMovementType;
  amount: number;
  reason: string;
  order_id: number | null;
  ref_no: string;
  expense_id: number | null;
  created_by_name: string | null;
  created_at: string;
}

export interface Denomination {
  value: number;
  count: number;
}

export interface CashShift {
  id: number;
  shift_no: string;
  user_id: number;
  user_name: string;
  status: ShiftStatus;
  opening_float: number;
  opening_notes: string;
  opened_at: string;
  closed_at: string | null;
  closed_by_name: string | null;
  counted_cash: number | null;
  denominations: Denomination[];
  closing_notes: string;
  expected_cash: number | null;
  variance: number | null;
  over_tolerance: boolean;
  cash_sales: number | null;
  card_sales: number;
  online_sales: number;
  pay_ins: number;
  pay_outs: number;
  drops: number;
  cash_refunds: number;
  payment_count: number;
  order_count: number;
  discount_total: number;
  void_count: number;
  void_value: number;
  total_sales: number | null;
  reviewed_at: string | null;
  reviewed_by_name: string | null;
  review_notes: string;
  expected_hidden: boolean;
  movements: CashMovement[];
}

// ------------------------------------------------------------------ staff roster / time clock

export interface StaffMember {
  id: number;
  full_name: string;
  role: Role;
  hourly_rate: number | null;
}

export interface RosterShift {
  id: number;
  user_id: number;
  user_name: string;
  user_role: Role;
  shift_date: string;
  start_at: string;
  end_at: string;
  start_time: string;
  end_time: string;
  break_minutes: number;
  paid_hours: number;
  position: string;
  notes: string;
  status: "draft" | "published" | "cancelled";
  published_at: string | null;
  estimated_cost: number | null;
}

export interface RosterTotals {
  user_id?: number | null;
  user_name?: string | null;
  day?: string | null;
  shifts: number;
  paid_hours: number;
  estimated_cost: number | null;
}

export interface Roster {
  date_from: string;
  date_to: string;
  shifts: RosterShift[];
  people: RosterTotals[];
  days: RosterTotals[];
  paid_hours: number;
  estimated_cost: number | null;
  shift_count: number;
}

export interface TimeEntry {
  id: number;
  user_id: number;
  user_name: string;
  user_role: Role;
  work_date: string;
  clock_in_at: string;
  clock_out_at: string | null;
  status: "open" | "closed" | "approved";
  on_break: boolean;
  break_started_at: string | null;
  break_minutes: number;
  worked_hours: number;
  roster_shift_id: number | null;
  scheduled_start: string | null;
  scheduled_end: string | null;
  position: string;
  late_minutes: number;
  is_late: boolean;
  left_early_minutes: number;
  left_early: boolean;
  needs_attention: boolean;
  notes: string;
  edited_at: string | null;
  edited_by_name: string | null;
  edit_reason: string;
  approved_at: string | null;
  approved_by_name: string | null;
  cash_shifts: string[];
  estimated_cost: number | null;
}

export interface ClockStatus {
  user_id: number;
  user_name: string;
  clocked_in: boolean;
  entry: TimeEntry | null;
  shift: { id: number; start_at: string; end_at: string; position: string; break_minutes: number } | null;
  open_cash_shift: string | null;
  require_clock_in_for_till: boolean;
}

export interface TimesheetRow {
  user_id: number;
  user_name: string;
  user_role: Role;
  scheduled_shifts: number;
  scheduled_hours: number;
  entries: number;
  worked_hours: number;
  break_hours: number;
  difference_hours: number;
  overtime_hours: number;
  late_count: number;
  late_minutes: number;
  left_early_count: number;
  no_shows: number;
  open_entries: number;
  unapproved_entries: number;
  hourly_rate: number | null;
  estimated_cost: number | null;
}

export interface Timesheet {
  date_from: string;
  date_to: string;
  weekly_overtime_hours: number;
  rows: TimesheetRow[];
  scheduled_hours: number;
  worked_hours: number;
  overtime_hours: number;
  estimated_cost: number | null;
  no_show_shifts: { id: number; user_id: number; user_name: string; shift_date: string; start_at: string; end_at: string; position: string }[];
}

// --------------------------------------------------------------------------- reservations / waitlist

export type ReservationStatus = "booked" | "seated" | "cancelled" | "no_show";

export interface Reservation {
  id: number;
  reservation_no: string;
  customer_id: number | null;
  guest_name: string;
  guest_phone: string;
  party_size: number;
  reserved_at: string;
  end_at: string | null;
  duration_minutes: number;
  table_id: number | null;
  table_name: string | null;
  special_requests: string;
  status: ReservationStatus;
  late: boolean;
  order_id: number | null;
  order_no: string | null;
  seated_at: string | null;
  cancelled_at: string | null;
  cancel_reason: string;
  created_at: string;
}

export interface TableAvailability {
  table_id: number;
  name: string;
  area_name: string | null;
  capacity: number;
  fits: boolean;
  free: boolean;
  conflict: string | null;
}

export interface WaitlistEntry {
  id: number;
  guest_name: string;
  guest_phone: string;
  party_size: number;
  quoted_wait_minutes: number | null;
  notes: string;
  status: "waiting" | "seated" | "no_show" | "cancelled";
  table_id: number | null;
  table_name: string | null;
  order_id: number | null;
  order_no: string | null;
  seated_at: string | null;
  removed_at: string | null;
  created_at: string;
  position: number | null;
  waited_minutes: number;
  estimated_wait_minutes: number | null;
  suggested_table_id: number | null;
  suggested_table_name: string | null;
}

export interface WaitlistBoard {
  avg_turn_minutes: number;
  entries: WaitlistEntry[];
}

// ---------------------------------------------------------------- roles, permissions, audit log

export interface PermissionInfo {
  key: string;
  group: string;
  label: string;
  description: string;
  admin_only: boolean;
}

export interface RoleInfo {
  key: string;
  name: string;
  description: string;
  is_system: boolean;
  locked: boolean;
  permissions: string[];
  user_count: number;
}

export interface AuditEntry {
  id: number;
  created_at: string;
  user_id: number | null;
  user_name: string;
  user_role: string;
  action: string;
  action_label: string;
  entity_type: string;
  entity_id: string;
  summary: string;
  before: Record<string, unknown> | null;
  after: Record<string, unknown> | null;
  source: "user" | "agent" | "system" | string;
  agent: string;
}

export interface AuditPage {
  total: number;
  items: AuditEntry[];
}

// --------------------------------------------------------------------------- device manager

export type DeviceKind = "receipt_printer" | "kitchen_printer" | "kds_screen" | "card_reader";
export type DeviceConnection = "network" | "usb" | "bluetooth" | "browser" | "standalone";
export type DeviceStatus = "online" | "offline" | "unknown" | "not_paired" | "not_monitored" | "disabled";

export interface KitchenStation {
  id: number;
  name: string;
  sort_order: number;
  is_active: boolean;
  category_ids: number[];
  category_names: string[];
  device_count: number;
}

export interface Device {
  id: number;
  name: string;
  kind: DeviceKind;
  kind_label: string;
  connection: DeviceConnection;
  connection_label: string;
  host: string;
  port: number | null;
  effective_port: number | null;
  paper_width: 58 | 80;
  copies: number;
  open_drawer: boolean;
  provider: string;
  terminal_id: string;
  notes: string;
  is_active: boolean;
  station_ids: number[];
  station_names: string[];
  status: DeviceStatus;
  last_seen_at: string | null;
  last_checked_at: string | null;
  last_error: string;
  paired: boolean;
  paired_at: string | null;
  pairing_code: string | null;
  pairing_expires_at: string | null;
  created_at: string;
}

export interface ThisDevice {
  id: number;
  name: string;
  station_ids: number[];
  station_names: string[];
}

// --------------------------------------------------------------------------- AI Order Assistant

export interface OrderReadLine {
  /** The words of the pasted text this line came from. */
  source_text: string;
  menu_item_id: number;
  name: string;
  quantity: number;
  option_ids: number[];
  modifiers: { group_name: string; option_name: string; price: number }[];
  /** Menu price plus option up-charges, from the server (never from the AI). */
  unit_price: number;
  notes: string;
  unsure: boolean;
  unsure_reason: string;
}

export interface OrderReadUnmatched {
  source_text: string;
  reason: string;
  candidates: { menu_item_id: number; name: string; price: number }[];
}

export interface OrderReadResult {
  order_type: OrderType | null;
  /** True when the text didn't say and the POS's current type was used. */
  order_type_guessed: boolean;
  customer_name: string;
  customer_phone: string;
  delivery_address: string;
  known_customer: boolean;
  order_notes: string;
  lines: OrderReadLine[];
  unmatched: OrderReadUnmatched[];
}

// ------------------------------------------------------------------ online orders (customer chat)

export interface OnlineOrderLine {
  menu_item_id: number;
  name: string;
  quantity: number;
  option_ids: number[];
  modifiers: { group_name: string; option_name: string; price: number }[];
  unit_price: number;
  line_total: number;
  notes: string;
}

export interface OnlineOrder {
  id: number;
  ref: string;
  channel: "web" | "whatsapp";
  status: "pending" | "accepted" | "rejected";
  order_type: "takeaway" | "delivery";
  customer_name: string;
  customer_phone: string;
  delivery_address: string;
  notes: string;
  lines: OnlineOrderLine[];
  subtotal: number;
  tax_amount: number;
  delivery_fee: number;
  total: number;
  order_id: number | null;
  order_no: string | null;
  reject_reason: string;
  decided_by: string | null;
  decided_at: string | null;
  created_at: string;
}

export interface OnlineOrdersSummary {
  pending: number;
  enabled: boolean;
  ai_configured: boolean;
  whatsapp_configured: boolean;
}

// ------------------------------------------------------------------ network printing

export interface ReceiptPrinterInfo {
  available: boolean;
  device_id: number | null;
  name: string;
  paper_width: number;
}

export interface PrintResult {
  printed: boolean;
  reason: "" | "no_printer" | "error";
  error: string;
  device_id: number | null;
  device_name: string;
  drawer_opened: boolean;
}
