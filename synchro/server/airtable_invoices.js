// Invoice files from the client's Airtable base „Фактури“ into Synchro. Airtable is READ ONLY: every request here is a GET
// (operator rule: no write to Airtable under any circumstances). Nothing changes in Synchro without apply = true.
//
// Invoices table: each PDF in „Invoice Photo“ is attached to the Synchro invoice it belongs to (documents.transaction_id),
// matched by the invoice number and, when a number is in Synchro more than once, by the amount in EUR (BGN amounts at the
// fixed rate, rounded per invoice, as the invoices were imported). An invoice that is „Cancel“ in Airtable and still open
// here is voided through the same path as the „Анулирай“ button. Other status differences are only reported.
// COMMISSION table: the partner (UBC) invoice PDFs are stored once per file content (the same PDF is attached to many
// rows) as incoming invoice files, linked to the employer when every row carrying the file names the same client.
// Running it again copies nothing twice: a file is known by its content (sha256) on the same invoice / as incoming file.
import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { tx, FILES_DIR } from './db.js';
import { record } from './core.js';
import { voidTransaction } from './domain.js';

export const BASE = 'appr3pHDJ0okjgIJK';   // Airtable base „Фактури“ (СТАФ КОНСУЛТИНГ's invoices)
export const TABLES = { invoices: 'tblJLDtLnHyg6rNUV', clients: 'tbl3LBDIAqITswK5Y', commission: 'tbl181GYW0d2Vqnug' };
export const FIRM_CODE = 'SC';              // the Synchro firm the base belongs to (incoming files without an invoice row)
export const BGN_PER_EUR = 1.95583;         // the fixed conversion rate
export const CANCEL_REASON = 'Cancel в Airtable';
const r2 = x => Math.round((Number(x) || 0) * 100) / 100;
const nameKey = s => String(s || '').toLowerCase().replace(/["'„“”«»,.\-–—]/g, ' ').replace(/\s+/g, ' ').trim();

/** Read-only Airtable access. fetchFn is injectable for tests; only GET is ever sent. */
export function airtableReader(token, fetchFn = fetch) {
  const get = async (url, headers) => {
    const r = await fetchFn(String(url), { method: 'GET', headers });
    if (!r.ok) throw new Error(`Airtable GET ${r.status}`);
    return r;
  };
  return {
    async records(table) {
      const out = []; let offset;
      do {
        const u = new URL(`https://api.airtable.com/v0/${BASE}/${table}`);
        if (offset) u.searchParams.set('offset', offset);
        const j = await (await get(u, { Authorization: `Bearer ${token}` })).json();
        out.push(...j.records); offset = j.offset;
      } while (offset);
      return out;
    },
    // attachment URLs are signed: the token is not sent with them
    async bytes(url) { return Buffer.from(await (await get(url, {})).arrayBuffer()); },
  };
}

/** The Synchro invoice an Airtable invoice record means, or null with the reason. */
export function matchInvoice(db, f) {
  const no = String(f['Invoice Number'] || '').trim();
  if (!no) return { t: null, why: 'без номер' };
  const eur = f['Amount (euro)'] != null ? r2(f['Amount (euro)']) : f['Amount (BNG)'] != null ? r2(f['Amount (BNG)'] / BGN_PER_EUR) : null;
  const same = db.prepare("SELECT * FROM transactions WHERE kind = 'invoice' AND doc_no = ?").all(no);
  if (same.length === 1) return { t: same[0], eur };
  if (!same.length) return { t: null, why: `№ ${no} го няма в Synchro` };
  const byAmount = eur == null ? [] : same.filter(t => Math.abs(t.amount - eur) < 0.006);
  if (byAmount.length === 1) return { t: byAmount[0], eur };
  return { t: null, why: `№ ${no} е ${same.length} пъти в Synchro и сумата не ги различава` };
}

const knownOnInvoice = (db, tid, sha) => !!db.prepare(`SELECT 1 FROM documents d JOIN document_versions v ON v.document_id = d.id
  WHERE d.transaction_id = ? AND v.sha256 = ?`).get(tid, sha);
const knownIncoming = (db, sha) => !!db.prepare(`SELECT 1 FROM documents d JOIN document_versions v ON v.document_id = d.id
  WHERE d.category = 'invoice' AND d.transaction_id IS NULL AND v.sha256 = ?`).get(sha);

/** Store one file as a new document (version 1). Written to disk first, removed again if the database write fails. */
function storeFile(db, filesDir, buf, att, doc) {
  fs.mkdirSync(filesDir, { recursive: true });
  const stored = crypto.randomBytes(16).toString('hex');
  const file = path.join(filesDir, stored);
  fs.writeFileSync(file, buf);
  try {
    return tx(db, () => {
      const sha = crypto.createHash('sha256').update(buf).digest('hex');
      const did = Number(db.prepare(`INSERT INTO documents(order_id, category, title, current_version, created_by, firm_id, transaction_id, employer_id, source, source_ref)
        VALUES (NULL, 'invoice', ?, 1, NULL, ?, ?, ?, ?, ?)`).run(doc.title, doc.firm_id, doc.transaction_id ?? null, doc.employer_id ?? null, doc.source, att.id || null).lastInsertRowid);
      db.prepare(`INSERT INTO document_versions(document_id, version, filename, stored_name, mime, size, sha256, uploaded_by, firm_id)
        VALUES (?, 1, ?, ?, ?, ?, ?, NULL, ?)`).run(did, att.filename || 'file.pdf', stored, att.type || null, buf.length, sha, doc.firm_id);
      record(db, null, { type: 'document.uploaded', entity_type: 'document', entity_id: did, action: 'upload',
        after: { title: doc.title, version: 1, source: doc.source }, module: 'finance' });
      return did;
    });
  } catch (e) { fs.rmSync(file, { force: true }); throw e; }
}

/**
 * One run. reader = airtableReader(...). apply = false only reports what would happen.
 * Returns { invoices, files_new, files_known, unmatched, voids, void_blocked, status_diffs, incoming_new, incoming_known, errors }.
 */
export async function syncInvoiceFiles(db, reader, { apply = false, filesDir = FILES_DIR } = {}) {
  const rep = { invoices: 0, files_new: 0, files_known: 0, unmatched: [], voids: [], void_blocked: [], status_diffs: [],
    incoming_new: 0, incoming_known: 0, errors: [] };

  for (const rec of await reader.records(TABLES.invoices)) {
    const f = rec.fields || {};
    rep.invoices++;
    const { t, why } = matchInvoice(db, f);
    if (!t) { rep.unmatched.push(`${f['Invoice Number'] || rec.id}: ${why}`); continue; }
    for (const att of f['Invoice Photo'] || []) {
      try {
        const buf = await reader.bytes(att.url);
        const sha = crypto.createHash('sha256').update(buf).digest('hex');
        if (knownOnInvoice(db, t.id, sha)) { rep.files_known++; continue; }
        rep.files_new++;
        if (apply) storeFile(db, filesDir, buf, att, { title: `Фактура ${t.doc_no}`, firm_id: t.firm_id, transaction_id: t.id,
          employer_id: t.employer_id, source: 'airtable' });
      } catch (e) { rep.errors.push(`${t.doc_no} ${att.filename || ''}: ${e.message}`); }
    }
    const st = String(f.Status || '');
    if (st === 'Cancel' && t.status !== 'void') {
      const paid = db.prepare("SELECT 1 FROM transactions WHERE invoice_id = ? AND kind = 'receipt' AND status = 'active'").get(t.id);
      if (paid) { rep.void_blocked.push(`${t.doc_no} (${t.counterparty || ''}): има плащане – не е анулирана`); continue; }
      rep.voids.push(`${t.doc_no} ${t.counterparty || ''} ${t.amount} EUR`);
      if (apply) tx(db, () => voidTransaction(db, null, db.prepare('SELECT * FROM transactions WHERE id = ?').get(t.id), CANCEL_REASON));
    } else if ((st === 'Paid') !== (t.status === 'paid') || (st === 'Cancel') !== (t.status === 'void')) {
      rep.status_diffs.push(`${t.doc_no}: Airtable ${st || '—'}, Synchro ${t.status}`);
    }
  }

  // COMMISSION: incoming partner invoices, once per file content
  const clients = new Map((await reader.records(TABLES.clients)).map(r => [r.id, r.fields?.['Client Name'] || '']));
  const employers = db.prepare('SELECT id, name, firm_id FROM employers').all();
  const firm = db.prepare('SELECT id FROM firms WHERE code = ?').get(FIRM_CODE);
  const files = new Map();   // sha -> { buf, att, clients: Set }
  for (const rec of await reader.records(TABLES.commission)) {
    const f = rec.fields || {};
    for (const att of f['Advance UBC invoice'] || []) {
      try {
        const buf = await reader.bytes(att.url);
        const sha = crypto.createHash('sha256').update(buf).digest('hex');
        if (!files.has(sha)) files.set(sha, { buf, att, clients: new Set() });
        for (const c of f.Clients || []) files.get(sha).clients.add(clients.get(c) || '');
      } catch (e) { rep.errors.push(`COMMISSION ${att.filename || ''}: ${e.message}`); }
    }
  }
  for (const [sha, x] of files) {
    if (knownIncoming(db, sha)) { rep.incoming_known++; continue; }
    rep.incoming_new++;
    if (!apply) continue;
    const names = [...x.clients].filter(Boolean);
    const emp = names.length && new Set(names.map(nameKey)).size === 1 ? employers.find(e => nameKey(e.name) === nameKey(names[0])) : null;
    try {
      storeFile(db, filesDir, x.buf, x.att, { title: `Входяща фактура (COMMISSION): ${x.att.filename || ''}`.trim(),
        firm_id: emp?.firm_id ?? firm?.id ?? 1, employer_id: emp?.id ?? null, source: 'airtable-commission' });
    } catch (e) { rep.errors.push(`COMMISSION ${x.att.filename || ''}: ${e.message}`); }
  }
  return rep;
}
