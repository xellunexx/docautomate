// Invoice PDFs from Airtable „Фактури“: attached to their invoice, copied once, Cancel voids, COMMISSION once per file.
// All names, numbers and files are made up; Airtable is a fake (nothing leaves the machine).
import test from 'node:test';
import assert from 'node:assert/strict';
import path from 'node:path';
import fs from 'node:fs';
import { start } from './helpers.mjs';
import { syncInvoiceFiles, airtableReader, TABLES } from '../server/airtable_invoices.js';

function seed(db) {
  const e1 = Number(db.prepare("INSERT INTO employers(code, name, firm_id) VALUES ('RB-1', 'АЛФА ООД', 1)").run().lastInsertRowid);
  const e2 = Number(db.prepare("INSERT INTO employers(code, name, firm_id) VALUES ('RB-2', 'БЕТА ЕООД', 1)").run().lastInsertRowid);
  const inv = (code, no, amount, emp, status = 'active') => Number(db.prepare(`INSERT INTO transactions(code, kind, employer_id, category, doc_no, tx_date, due_date, amount, vat, counterparty, status, firm_id)
    VALUES (?, 'invoice', ?, 'airtable_import', ?, '2026-11-01', '2026-11-08', ?, 0, 'АЛФА ООД', ?, 1)`).run(code, emp, no, amount, status).lastInsertRowid);
  const ids = { e1, e2,
    a: inv('FA-SC-0001', '0000000001', 100, e1, 'paid'),
    twin160: inv('FA-SC-0002', '0000000060', 160, e1, 'paid'), twin856: inv('FA-SC-0003', '0000000060', 856, e1, 'paid'),
    bgn: inv('FA-SC-0004', '0000000004', 1687.26, e2), cancelledPaid: inv('FA-SC-0005', '0000000005', 50, e2) };
  db.prepare("INSERT INTO transactions(code, kind, invoice_id, employer_id, tx_date, amount, vat, status, firm_id) VALUES ('PR-0001', 'receipt', ?, ?, '2026-11-02', 50, 0, 'active', 1)").run(ids.cancelledPaid, e2);
  return ids;
}

function fakeAirtable() {
  const pdf = n => Buffer.from(`%PDF-1.4 fake ${n}`);
  const files = { 'u:a': pdf('a'), 'u:60a': pdf('60a'), 'u:60b': pdf('60b'), 'u:4': pdf('4'), 'u:ubc1': pdf('ubc1'), 'u:ubc1-again': pdf('ubc1'), 'u:ubc2': pdf('ubc2') };
  const att = (id, url, filename) => ({ id, url, filename, type: 'application/pdf' });
  const tables = {
    [TABLES.invoices]: [
      { id: 'rec1', fields: { 'Invoice Number': '0000000001', 'Amount (euro)': 100, Status: 'Paid', 'Invoice Photo': [att('att1', 'u:a', 'Ф-ра 0000000001.pdf')] } },
      { id: 'rec2', fields: { 'Invoice Number': '0000000060', 'Amount (euro)': 856, Status: 'Paid', 'Invoice Photo': [att('att2', 'u:60b', 'Ф-ра 60 б.pdf')] } },
      { id: 'rec3', fields: { 'Invoice Number': '0000000060', 'Amount (euro)': 160, Status: 'Paid', 'Invoice Photo': [att('att3', 'u:60a', 'Ф-ра 60 а.pdf')] } },
      { id: 'rec4', fields: { 'Invoice Number': '0000000004', 'Amount (BNG)': 3300, Status: 'Cancel', 'Invoice Photo': [att('att4', 'u:4', 'Ф-ра 4.pdf')] } },
      { id: 'rec5', fields: { 'Invoice Number': '0000000005', 'Amount (euro)': 50, Status: 'Cancel' } },
      { id: 'rec6', fields: { 'Invoice Number': '0000000099', 'Amount (euro)': 1, Status: 'Paid', 'Invoice Photo': [att('att6', 'u:a', 'x.pdf')] } },
    ],
    [TABLES.clients]: [{ id: 'recC1', fields: { 'Client Name': 'Бета ЕООД' } }],
    [TABLES.commission]: [
      { id: 'recK1', fields: { Clients: ['recC1'], 'Advance UBC invoice': [att('k1', 'u:ubc1', 'Фактура 379.pdf')] } },
      { id: 'recK2', fields: { 'Advance UBC invoice': [att('k2', 'u:ubc1-again', 'Фактура 379.pdf')] } },
      { id: 'recK3', fields: { 'Advance UBC invoice': [att('k3', 'u:ubc2', 'invoice-503.pdf')] } },
    ],
  };
  return { records: async t => structuredClone(tables[t] || []), bytes: async u => files[u] };
}

const docsOf = (db, tid) => db.prepare(`SELECT d.title, d.source, d.source_ref, v.filename, v.stored_name FROM documents d JOIN document_versions v ON v.document_id = d.id
  WHERE d.transaction_id = ? ORDER BY d.id`).all(tid);

test('report only by default: nothing is written', async () => {
  const t = await start();
  try {
    const ids = seed(t.db);
    const rep = await syncInvoiceFiles(t.db, fakeAirtable(), { filesDir: path.join(t.dir, 'files') });
    assert.equal(rep.files_new, 4); assert.equal(rep.incoming_new, 2);
    assert.deepEqual(rep.voids.length, 1); assert.equal(rep.void_blocked.length, 1); assert.equal(rep.unmatched.length, 1);
    assert.equal(t.db.prepare('SELECT COUNT(*) n FROM documents').get().n, 0);
    assert.equal(t.db.prepare('SELECT status FROM transactions WHERE id = ?').get(ids.bgn).status, 'active');
  } finally { await t.stop(); }
});

test('apply: each PDF on its invoice, twins told apart by amount, BGN amount converted, copied once', async () => {
  const t = await start();
  try {
    const ids = seed(t.db);
    const filesDir = path.join(t.dir, 'files');
    const rep = await syncInvoiceFiles(t.db, fakeAirtable(), { apply: true, filesDir });
    assert.deepEqual(rep.errors, []);
    assert.deepEqual(docsOf(t.db, ids.a).map(d => d.filename), ['Ф-ра 0000000001.pdf']);
    assert.deepEqual(docsOf(t.db, ids.twin160).map(d => d.filename), ['Ф-ра 60 а.pdf']);
    assert.deepEqual(docsOf(t.db, ids.twin856).map(d => d.filename), ['Ф-ра 60 б.pdf']);
    assert.deepEqual(docsOf(t.db, ids.bgn).map(d => d.filename), ['Ф-ра 4.pdf']);
    for (const d of docsOf(t.db, ids.a)) assert.ok(fs.existsSync(path.join(filesDir, d.stored_name)));
    assert.match(rep.unmatched[0], /0000000099/);
    const again = await syncInvoiceFiles(t.db, fakeAirtable(), { apply: true, filesDir });
    assert.equal(again.files_new, 0); assert.equal(again.files_known, 4);
    assert.equal(again.incoming_new, 0); assert.equal(again.incoming_known, 2);
    assert.equal(t.db.prepare('SELECT COUNT(*) n FROM documents').get().n, 6);
  } finally { await t.stop(); }
});

test('Cancel in Airtable voids an unpaid invoice the „Анулирай“ way; a paid one is only reported', async () => {
  const t = await start();
  try {
    const ids = seed(t.db);
    const rep = await syncInvoiceFiles(t.db, fakeAirtable(), { apply: true, filesDir: path.join(t.dir, 'files') });
    const v = t.db.prepare('SELECT status, description FROM transactions WHERE id = ?').get(ids.bgn);
    assert.equal(v.status, 'void'); assert.match(v.description, /анулирано: Cancel в Airtable/);
    assert.equal(t.db.prepare("SELECT COUNT(*) n FROM events WHERE type = 'transaction.voided' AND entity_id = ?").get(ids.bgn).n, 1);
    assert.equal(t.db.prepare('SELECT status FROM transactions WHERE id = ?').get(ids.cancelledPaid).status, 'active');
    assert.match(rep.void_blocked[0], /0000000005/);
    const again = await syncInvoiceFiles(t.db, fakeAirtable(), { apply: true, filesDir: path.join(t.dir, 'files') });
    assert.equal(again.voids.length, 0);
  } finally { await t.stop(); }
});

test('COMMISSION: one file per content, linked to the client when the rows name one', async () => {
  const t = await start();
  try {
    const ids = seed(t.db);
    await syncInvoiceFiles(t.db, fakeAirtable(), { apply: true, filesDir: path.join(t.dir, 'files') });
    const inc = t.db.prepare("SELECT d.employer_id, v.filename FROM documents d JOIN document_versions v ON v.document_id = d.id WHERE d.source = 'airtable-commission' ORDER BY v.filename").all();
    assert.deepEqual(inc.map(r => r.filename), ['invoice-503.pdf', 'Фактура 379.pdf']);
    assert.equal(inc.find(r => r.filename === 'Фактура 379.pdf').employer_id, ids.e2);   // „Бета ЕООД“ = „БЕТА ЕООД“
    assert.equal(inc.find(r => r.filename === 'invoice-503.pdf').employer_id, null);
  } finally { await t.stop(); }
});

test('the invoice list carries the PDF link, the file opens, incoming files are listed', async () => {
  const t = await start();
  try {
    const ids = seed(t.db);
    await syncInvoiceFiles(t.db, fakeAirtable(), { apply: true, filesDir: path.join(t.dir, 'files') });
    // the route serves files from the service's files folder: put the test's copies there
    const { FILES_DIR } = await import('../server/db.js');
    fs.mkdirSync(FILES_DIR, { recursive: true });
    const stored = docsOf(t.db, ids.a)[0].stored_name;
    fs.copyFileSync(path.join(t.dir, 'files', stored), path.join(FILES_DIR, stored));
    try {
      const list = await t.admin.get('/api/transactions?kind=invoice');
      assert.equal(list.status, 200);
      const row = list.data.find(r => r.id === ids.a);
      assert.equal(row.files.length, 1); assert.equal(row.files[0].filename, 'Ф-ра 0000000001.pdf');
      const res = await fetch(`${t.base}/api/documents/${row.files[0].vid}/file`, { headers: { cookie: await cookieOf(t) } });
      assert.equal(res.status, 200); assert.equal(res.headers.get('content-type'), 'application/pdf');
      assert.equal((await res.text()).startsWith('%PDF'), true);
      const inc = await t.admin.get('/api/finance/incoming-files');
      assert.equal(inc.status, 200); assert.equal(inc.data.length, 2);
    } finally { fs.rmSync(path.join(FILES_DIR, stored), { force: true }); }
  } finally { await t.stop(); }
});

test('the Airtable reader only ever sends GET, and never sends the token with a file link', async () => {
  const seen = [];
  const fetchFn = async (url, opt) => { seen.push({ url, method: opt.method, auth: !!opt.headers?.Authorization });
    return url.includes('api.airtable.com') ? new Response(JSON.stringify({ records: [] })) : new Response('%PDF'); };
  const r = airtableReader('tok', fetchFn);
  await r.records(TABLES.invoices); await r.bytes('https://v5.airtableusercontent.com/x');
  assert.deepEqual(seen.map(s => s.method), ['GET', 'GET']);
  assert.deepEqual(seen.map(s => s.auth), [true, false]);
});

async function cookieOf(t) {
  const res = await fetch(`${t.base}/api/auth/login`, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ username: 'admin', password: 'password123' }) });
  return res.headers.get('set-cookie').split(';')[0];
}
