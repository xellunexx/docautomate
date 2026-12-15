// a3: the firm context every finance query goes through. One module, never per-route ad-hoc checks.
// req.firmIds / req.activeFirmId are set by the access middleware (agent A4's lane). When the
// middleware is absent every firm is visible — the helpers here never crash on a bare req.
import { HttpError } from './core.js';

export function allFirms(db) {
  return db.prepare('SELECT id, code, name FROM firms ORDER BY id').all();
}

/** The first firm (lowest id) — the senior ledger; created data lands here when no firmer context exists. */
export function firstFirmId(db) {
  return db.prepare('SELECT id FROM firms ORDER BY id LIMIT 1').get()?.id ?? null;
}

/** Firm ids the request may see: the middleware list when present (even an empty one means none), otherwise all. */
export function visibleFirmIds(req, db) {
  if (Array.isArray(req.firmIds)) return req.firmIds.map(Number);
  return allFirms(db).map(f => f.id);
}

/** SQL fragment `AND <col> IN (…)` for the visible firms — or a never-true condition when nothing is visible. */
export function firmIn(req, db, col = 'firm_id', ids = null) {
  const vis = ids ?? visibleFirmIds(req, db);
  if (!vis.length) return { sql: ` AND 1=0`, args: [] };
  return { sql: ` AND ${col} IN (${vis.map(() => '?').join(',')})`, args: vis };
}

/** Read scope: visible firms, narrowed to the ?firm= query parameter when given (and it must be visible). */
export function readFirmIds(req, db) {
  const vis = visibleFirmIds(req, db);
  const q = req.query?.firm;
  if (q == null || q === '') return vis;
  const one = Number(q);
  if (!vis.includes(one)) throw new HttpError(403, 'Нямате достъп до тази фирма');
  return [one];
}

/** Write scope: which firm a new object belongs to.
 *  explicit (body firm_id) → req.activeFirmId → the single visible firm → the first firm. Never crashes. */
export function resolveWriteFirmId(req, db, explicit = null) {
  const vis = visibleFirmIds(req, db);
  const pick = explicit != null && explicit !== '' ? Number(explicit) : req.activeFirmId != null ? Number(req.activeFirmId) : null;
  if (pick != null) {
    if (!vis.includes(pick)) throw new HttpError(403, 'Нямате достъп до тази фирма');
    return pick;
  }
  if (vis.length === 1) return vis[0];
  return vis[0] ?? firstFirmId(db);
}

export function firmById(db, id) {
  return db.prepare('SELECT id, code, name FROM firms WHERE id = ?').get(id);
}

/** id → {code, name} so combined lists can label every row with its firm. */
export function firmLabelMap(db) {
  return Object.fromEntries(allFirms(db).map(f => [f.id, f]));
}
