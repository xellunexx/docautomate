// Invoice PDFs from Airtable „Фактури“ into Synchro (see server/airtable_invoices.js). Airtable is only read.
//   node --env-file=<Docautomate .env> scripts/airtable-invoices.mjs            report only (default)
//   node --env-file=<Docautomate .env> scripts/airtable-invoices.mjs --apply    copy the files, void the cancelled
// Token: AIRTABLE_INVOICES_TOKEN. Database: ERP_DATA/erp.db (as the service). Back up erp.db before --apply.
import path from 'node:path';
import { openDb, DATA_DIR } from '../server/db.js';
import { airtableReader, syncInvoiceFiles } from '../server/airtable_invoices.js';

const apply = process.argv.includes('--apply');
const token = (process.env.AIRTABLE_INVOICES_TOKEN || '').trim();
if (!token) { console.error('AIRTABLE_INVOICES_TOKEN липсва'); process.exit(2); }
const db = openDb(path.join(DATA_DIR, 'erp.db'));
try {
  const rep = await syncInvoiceFiles(db, airtableReader(token), { apply });
  console.log(apply ? 'ИЗПЪЛНЕНО' : 'САМО ОТЧЕТ (нищо не е променено; --apply за изпълнение)');
  console.log(JSON.stringify(rep, null, 1));
  process.exitCode = rep.errors.length ? 1 : 0;
} finally { db.close(); }
