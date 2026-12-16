// SQLite storage for the office ERP: one file, additive migrations, one transaction helper.
import { DatabaseSync } from 'node:sqlite';
import fs from 'node:fs';
import path from 'node:path';

// <repo>/data/erp next to Docautomate's own data (git-ignored); ERP_DATA overrides
export const DATA_DIR = process.env.ERP_DATA || path.resolve(import.meta.dirname, '..', '..', 'data', 'erp');
export const FILES_DIR = path.join(DATA_DIR, 'files');
export const BACKUP_DIR = path.join(DATA_DIR, 'backups');

const SCHEMA = `
CREATE TABLE IF NOT EXISTS departments (code TEXT PRIMARY KEY, name TEXT NOT NULL, color TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE COLLATE NOCASE, full_name TEXT NOT NULL,
  department TEXT NOT NULL REFERENCES departments(code), role TEXT NOT NULL,
  phone TEXT, email TEXT, pass_hash TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
  is_master INTEGER NOT NULL DEFAULT 0, primary_firm_id INTEGER,
  created_at TEXT NOT NULL DEFAULT (datetime('now')), row_version INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS sessions (token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), expires_at TEXT NOT NULL, active_firm_id INTEGER);
-- cross-agent contract: firm identity and explicit per-user firm grants
CREATE TABLE IF NOT EXISTS firms (id INTEGER PRIMARY KEY, code TEXT UNIQUE NOT NULL, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS user_firms(user_id INTEGER NOT NULL, firm_id INTEGER NOT NULL, granted_by INTEGER,
  granted_at TEXT, UNIQUE(user_id, firm_id));
CREATE TABLE IF NOT EXISTS role_permissions (
  role TEXT NOT NULL, resource TEXT NOT NULL, can_read INTEGER NOT NULL DEFAULT 0, can_write INTEGER NOT NULL DEFAULT 0,
  can_approve INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (role, resource));
CREATE TABLE IF NOT EXISTS user_overrides (
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, resource TEXT NOT NULL,
  can_read INTEGER, can_write INTEGER, can_approve INTEGER, PRIMARY KEY (user_id, resource));
CREATE TABLE IF NOT EXISTS counters (name TEXT PRIMARY KEY, value INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS stage_templates (id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
  department TEXT, sort INTEGER NOT NULL, days_single INTEGER NOT NULL DEFAULT 0, days_season INTEGER NOT NULL DEFAULT 0,
  days_extension INTEGER NOT NULL DEFAULT 0, active INTEGER NOT NULL DEFAULT 1);

CREATE TABLE IF NOT EXISTS employers (
  id INTEGER PRIMARY KEY,
  code TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  eik TEXT,
  vat_no TEXT,
  mol TEXT,
  contact_person TEXT,
  phone TEXT,
  email TEXT,
  address TEXT,
  notes TEXT,
  created_by INTEGER REFERENCES users(id),
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  row_version INTEGER NOT NULL DEFAULT 1,
  firm_id INTEGER NOT NULL DEFAULT 1 REFERENCES firms(id)
);

CREATE TABLE IF NOT EXISTS orders (
  id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE, employer_id INTEGER NOT NULL REFERENCES employers(id),
  title TEXT NOT NULL, position TEXT, workers_needed INTEGER NOT NULL DEFAULT 1, visa_type TEXT NOT NULL DEFAULT 'single_permit',
  source_country TEXT, salary REAL, work_address TEXT, needed_by TEXT, received_on TEXT,
  owner_id INTEGER REFERENCES users(id), agent_id INTEGER REFERENCES users(id),
  status TEXT NOT NULL DEFAULT 'active', current_stage TEXT, notes TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now')), row_version INTEGER NOT NULL DEFAULT 1,
  firm_id INTEGER NOT NULL DEFAULT 1 REFERENCES firms(id));
CREATE INDEX IF NOT EXISTS ix_orders_employer ON orders(employer_id);
CREATE TABLE IF NOT EXISTS order_stages (
  id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL REFERENCES orders(id), code TEXT NOT NULL, name TEXT NOT NULL,
  department TEXT, sort INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'pending', note TEXT,
  done_at TEXT, done_by INTEGER REFERENCES users(id), UNIQUE (order_id, code));
CREATE TABLE IF NOT EXISTS schedule_items (
  id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL REFERENCES orders(id), stage_code TEXT, name TEXT NOT NULL, department TEXT,
  start_date TEXT, end_date TEXT, baseline_start TEXT, baseline_end TEXT, sort INTEGER NOT NULL DEFAULT 0, note TEXT,
  row_version INTEGER NOT NULL DEFAULT 1);
CREATE INDEX IF NOT EXISTS ix_schedule_order ON schedule_items(order_id, sort);

CREATE TABLE IF NOT EXISTS contracts (
  id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE, order_id INTEGER NOT NULL UNIQUE REFERENCES orders(id),
  employer_id INTEGER NOT NULL REFERENCES employers(id), fee_per_worker REAL NOT NULL DEFAULT 0, workers INTEGER NOT NULL DEFAULT 1,
  vat_pct REAL NOT NULL DEFAULT 20, status TEXT NOT NULL DEFAULT 'draft', signed_on TEXT, valid_until TEXT, terms TEXT,
  current_version INTEGER NOT NULL DEFAULT 1, created_by INTEGER REFERENCES users(id),
  created_at TEXT NOT NULL DEFAULT (datetime('now')), row_version INTEGER NOT NULL DEFAULT 1,
  guarantee_months INTEGER NOT NULL DEFAULT 0, replacements_included INTEGER NOT NULL DEFAULT 0,
  firm_id INTEGER NOT NULL DEFAULT 1 REFERENCES firms(id));
CREATE TABLE IF NOT EXISTS contract_versions (
  id INTEGER PRIMARY KEY,
  contract_id INTEGER NOT NULL REFERENCES contracts(id),
  version INTEGER NOT NULL,
  reason TEXT,
  snapshot TEXT NOT NULL,
  created_by INTEGER REFERENCES users(id),
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  firm_id INTEGER NOT NULL DEFAULT 1 REFERENCES firms(id),
  UNIQUE (contract_id, version)
);
CREATE TABLE IF NOT EXISTS contract_payments (
  id INTEGER PRIMARY KEY,
  contract_id INTEGER NOT NULL REFERENCES contracts(id),
  sort INTEGER NOT NULL DEFAULT 0,
  label TEXT NOT NULL,
  trigger_stage TEXT,
  pct REAL,
  amount REAL NOT NULL,
  due_date TEXT,
  status TEXT NOT NULL DEFAULT 'planned',
  invoice_id INTEGER REFERENCES transactions(id),
  firm_id INTEGER NOT NULL DEFAULT 1 REFERENCES firms(id)
);
CREATE TABLE IF NOT EXISTS amendments (
  id INTEGER PRIMARY KEY,
  code TEXT NOT NULL UNIQUE,
  contract_id INTEGER NOT NULL REFERENCES contracts(id),
  title TEXT NOT NULL,
  reason TEXT,
  new_workers INTEGER,
  new_fee_per_worker REAL,
  new_valid_until TEXT,
  status TEXT NOT NULL DEFAULT 'pending',
  requested_by INTEGER REFERENCES users(id),
  decided_by INTEGER REFERENCES users(id),
  decided_at TEXT,
  decision_note TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  firm_id INTEGER NOT NULL DEFAULT 1 REFERENCES firms(id)
);

-- one ledger: invoices (вземане), receipts (постъпление по фактура), expenses (разход)
CREATE TABLE IF NOT EXISTS transactions (
  id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE, kind TEXT NOT NULL CHECK (kind IN ('invoice','receipt','expense')),
  order_id INTEGER REFERENCES orders(id), employer_id INTEGER REFERENCES employers(id), invoice_id INTEGER REFERENCES transactions(id),
  category TEXT, doc_no TEXT, tx_date TEXT NOT NULL, due_date TEXT, amount REAL NOT NULL, vat REAL NOT NULL DEFAULT 0,
  counterparty TEXT, worker_ref TEXT, description TEXT, status TEXT NOT NULL DEFAULT 'active',
  created_by INTEGER REFERENCES users(id), created_at TEXT NOT NULL DEFAULT (datetime('now')), method TEXT NOT NULL DEFAULT 'bank',
  firm_id INTEGER NOT NULL DEFAULT 1 REFERENCES firms(id));
CREATE INDEX IF NOT EXISTS ix_tx_order ON transactions(order_id, kind);
CREATE TABLE IF NOT EXISTS payment_requests (
  id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE, order_id INTEGER REFERENCES orders(id), category TEXT NOT NULL,
  amount REAL NOT NULL, payee TEXT NOT NULL, reason TEXT, due_date TEXT, status TEXT NOT NULL DEFAULT 'pending',
  requested_by INTEGER REFERENCES users(id), transaction_id INTEGER REFERENCES transactions(id),
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  firm_id INTEGER NOT NULL DEFAULT 1 REFERENCES firms(id));
CREATE TABLE IF NOT EXISTS approvals (
  id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE, order_id INTEGER REFERENCES orders(id), kind TEXT NOT NULL, entity_type TEXT NOT NULL,
  entity_id INTEGER NOT NULL, title TEXT NOT NULL, amount REAL, status TEXT NOT NULL DEFAULT 'pending', requested_by INTEGER REFERENCES users(id),
  decided_by INTEGER REFERENCES users(id), decision_note TEXT, created_at TEXT NOT NULL DEFAULT (datetime('now')), decided_at TEXT,
  firm_id INTEGER NOT NULL DEFAULT 1 REFERENCES firms(id),
  UNIQUE (entity_type, entity_id, kind));

-- where the workers live (настаняване): needed for the housing declaration and for the monthly cost
CREATE TABLE IF NOT EXISTS accommodations (
  id INTEGER PRIMARY KEY,
  order_id INTEGER REFERENCES orders(id),
  place TEXT NOT NULL,
  address TEXT,
  landlord TEXT,
  phone TEXT,
  date_from TEXT,
  date_to TEXT,
  beds INTEGER NOT NULL DEFAULT 0,
  occupied INTEGER NOT NULL DEFAULT 0,
  monthly_cost REAL NOT NULL DEFAULT 0,
  paid_by TEXT NOT NULL DEFAULT 'employer',
  note TEXT,
  created_by INTEGER REFERENCES users(id),
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  row_version INTEGER NOT NULL DEFAULT 1,
  firm_id INTEGER NOT NULL DEFAULT 1 REFERENCES firms(id)
);
-- сигнали: замяна по гаранция, напуснал/изчезнал работник, оплакване, проблем с документи
CREATE TABLE IF NOT EXISTS issues (
  id INTEGER PRIMARY KEY,
  code TEXT NOT NULL UNIQUE,
  order_id INTEGER NOT NULL REFERENCES orders(id),
  kind TEXT NOT NULL,
  title TEXT NOT NULL,
  description TEXT,
  worker_ref TEXT,
  status TEXT NOT NULL DEFAULT 'open',
  assigned_dept TEXT,
  in_guarantee INTEGER,
  reported_by INTEGER REFERENCES users(id),
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  resolved_at TEXT,
  resolution TEXT,
  row_version INTEGER NOT NULL DEFAULT 1,
  firm_id INTEGER NOT NULL DEFAULT 1 REFERENCES firms(id)
);
CREATE TABLE IF NOT EXISTS tasks (
  id INTEGER PRIMARY KEY,
  code TEXT NOT NULL UNIQUE,
  order_id INTEGER REFERENCES orders(id),
  title TEXT NOT NULL,
  description TEXT,
  assignee_id INTEGER REFERENCES users(id),
  assignee_dept TEXT,
  due_date TEXT,
  priority TEXT NOT NULL DEFAULT 'normal',
  status TEXT NOT NULL DEFAULT 'open',
  source_message_id INTEGER,
  dedupe_key TEXT UNIQUE,
  created_by INTEGER REFERENCES users(id),
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  done_at TEXT,
  firm_id INTEGER NOT NULL DEFAULT 1 REFERENCES firms(id)
);
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY,
  order_id INTEGER REFERENCES orders(id),
  parent_id INTEGER REFERENCES messages(id),
  body TEXT NOT NULL,
  mentions TEXT NOT NULL DEFAULT '[]',
  document_id INTEGER REFERENCES documents(id),
  author_id INTEGER REFERENCES users(id),
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  firm_id INTEGER NOT NULL DEFAULT 1 REFERENCES firms(id)
);
CREATE INDEX IF NOT EXISTS ix_messages_order ON messages(order_id, id);
CREATE TABLE IF NOT EXISTS documents (
  id INTEGER PRIMARY KEY,
  order_id INTEGER REFERENCES orders(id),
  category TEXT NOT NULL,
  title TEXT NOT NULL,
  current_version INTEGER NOT NULL DEFAULT 1,
  created_by INTEGER REFERENCES users(id),
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  firm_id INTEGER NOT NULL DEFAULT 1 REFERENCES firms(id),
  transaction_id INTEGER REFERENCES transactions(id),
  employer_id INTEGER REFERENCES employers(id),
  source TEXT,
  source_ref TEXT
);
CREATE TABLE IF NOT EXISTS document_versions (
  id INTEGER PRIMARY KEY,
  document_id INTEGER NOT NULL REFERENCES documents(id),
  version INTEGER NOT NULL,
  filename TEXT NOT NULL,
  stored_name TEXT NOT NULL,
  mime TEXT,
  size INTEGER NOT NULL,
  sha256 TEXT NOT NULL,
  uploaded_by INTEGER REFERENCES users(id),
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  firm_id INTEGER NOT NULL DEFAULT 1 REFERENCES firms(id),
  UNIQUE (document_id, version)
);

CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY,
  uid TEXT NOT NULL UNIQUE,
  dedupe_key TEXT NOT NULL UNIQUE,
  order_id INTEGER REFERENCES orders(id),
  type TEXT NOT NULL,
  origin_module TEXT NOT NULL,
  user_id INTEGER REFERENCES users(id),
  ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
  entity_type TEXT,
  entity_id INTEGER,
  prev_value TEXT,
  new_value TEXT,
  approval_status TEXT,
  affected_modules TEXT NOT NULL DEFAULT '[]',
  status TEXT NOT NULL DEFAULT 'pending',
  attempts INTEGER NOT NULL DEFAULT 0,
  last_error TEXT,
  next_attempt_at TEXT,
  processed_at TEXT,
  firm_id INTEGER NOT NULL DEFAULT 1 REFERENCES firms(id)
);
CREATE INDEX IF NOT EXISTS ix_events_status ON events(status, id);
CREATE INDEX IF NOT EXISTS ix_events_order ON events(order_id, id);
CREATE TABLE IF NOT EXISTS event_effects (id INTEGER PRIMARY KEY, event_id INTEGER NOT NULL REFERENCES events(id), handler TEXT NOT NULL,
  status TEXT NOT NULL, result TEXT, created_at TEXT NOT NULL DEFAULT (datetime('now')), UNIQUE (event_id, handler));
CREATE TABLE IF NOT EXISTS notifications (
  id INTEGER PRIMARY KEY,
  event_id INTEGER REFERENCES events(id),
  user_id INTEGER REFERENCES users(id),
  department TEXT,
  order_id INTEGER REFERENCES orders(id),
  title TEXT NOT NULL,
  body TEXT,
  link TEXT,
  severity TEXT NOT NULL DEFAULT 'info',
  author_id INTEGER REFERENCES users(id),
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  firm_id INTEGER NOT NULL DEFAULT 1 REFERENCES firms(id)
);
CREATE TABLE IF NOT EXISTS notification_reads (notification_id INTEGER NOT NULL REFERENCES notifications(id), user_id INTEGER NOT NULL REFERENCES users(id),
  read_at TEXT NOT NULL DEFAULT (datetime('now')), PRIMARY KEY (notification_id, user_id));
CREATE TABLE IF NOT EXISTS audit_log (
  id INTEGER PRIMARY KEY, ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')), user_id INTEGER REFERENCES users(id),
  order_id INTEGER REFERENCES orders(id), entity_type TEXT NOT NULL, entity_id INTEGER, action TEXT NOT NULL, before TEXT, after TEXT, module TEXT);
CREATE INDEX IF NOT EXISTS ix_audit_order ON audit_log(order_id, id);
CREATE TABLE IF NOT EXISTS reminders_log (
  id INTEGER PRIMARY KEY, entity_type TEXT NOT NULL, entity_id INTEGER NOT NULL, kind TEXT NOT NULL,
  bucket TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT (datetime('now')), UNIQUE (entity_type, entity_id, kind, bucket));
CREATE VIRTUAL TABLE IF NOT EXISTS search_index USING fts5(kind UNINDEXED, ref_id UNINDEXED, code, title, body, tokenize='unicode61 remove_diacritics 2');
`;

export function openDb(file) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  const db = new DatabaseSync(file);
  db.exec('PRAGMA journal_mode = WAL; PRAGMA foreign_keys = ON; PRAGMA busy_timeout = 5000; PRAGMA synchronous = NORMAL;');
  db.exec(SCHEMA);
  // sqlite cannot ALTER-ADD a REFERENCES column with a non-null default while foreign keys are enforced;
  // the migration only appends empty columns and backfills defaults, so enforcement is lifted for it and restored after
  db.exec('PRAGMA foreign_keys = OFF');
  migrateColumns(db);
  db.exec('PRAGMA foreign_keys = ON');
  // indexes on columns the migration may just have added (SCHEMA runs before it, so they cannot live there)
  db.exec('CREATE INDEX IF NOT EXISTS ix_doc_tx ON documents(transaction_id)');
  return db;
}

/** Additive migration: columns added to SCHEMA later are added to existing databases, so updates never lose data. */
function splitTopLevel(body) {
  const parts = []; let depth = 0, cur = '';
  for (const ch of body) { if (ch === '(') depth++; if (ch === ')') depth--; if (ch === ',' && depth === 0) { parts.push(cur); cur = ''; } else cur += ch; }
  if (cur.trim()) parts.push(cur);
  return parts.map(p => p.trim()).filter(Boolean);
}
export function migrateColumns(db) {
  const re = /CREATE TABLE IF NOT EXISTS (\w+) \(([\s\S]*?)\);\n/g;
  let m; const added = [];
  while ((m = re.exec(SCHEMA))) {
    const [, table, body] = m;
    const have = new Set(db.prepare(`PRAGMA table_info(${table})`).all().map(c => c.name));
    for (const def of splitTopLevel(body)) {
      const name = def.split(/\s+/)[0];
      if (/^(PRIMARY|UNIQUE|FOREIGN|CHECK|CONSTRAINT)$/i.test(name) || have.has(name)) continue;
      const expr = def.match(/DEFAULT\s+(\([^]*\))\s*$/i)?.[1];
      let safe = def.replace(/\bUNIQUE\b/gi, '');
      if (expr) safe = safe.replace(/DEFAULT\s+\([^]*\)\s*$/i, '').replace(/NOT NULL/i, '');
      else if (!/DEFAULT/i.test(safe)) safe = safe.replace(/NOT NULL/i, '');
      db.exec(`ALTER TABLE ${table} ADD COLUMN ${safe}`);
      if (expr) db.exec(`UPDATE ${table} SET ${name} = ${expr} WHERE ${name} IS NULL`);
      added.push(`${table}.${name}`);
    }
  }
  return added;
}

let depth = 0;
export function tx(db, fn) {
  if (depth > 0) { depth++; try { return fn(); } finally { depth--; } }
  db.exec('BEGIN IMMEDIATE');
  depth = 1;
  try { const r = fn(); db.exec('COMMIT'); return r; }
  catch (e) { try { db.exec('ROLLBACK'); } catch {} throw e; }
  finally { depth = 0; }
}

/** Running numbers: ZAQ-2026-001 for orders (per year), DOG-0001, FA-0001 … for the rest. */
export function nextCode(db, prefix, width = 4) {
  const yearly = prefix === 'ZAQ';
  const name = yearly ? `ZAQ-${new Date().getFullYear()}` : prefix;
  db.prepare('INSERT INTO counters(name, value) VALUES (?, 0) ON CONFLICT(name) DO NOTHING').run(name);
  db.prepare('UPDATE counters SET value = value + 1 WHERE name = ?').run(name);
  const v = db.prepare('SELECT value FROM counters WHERE name = ?').get(name).value;
  return `${name}-${String(v).padStart(yearly ? 3 : width, '0')}`;
}
