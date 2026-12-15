// Entry point: `node server/index.js` (or start-erp.bat). Port ERP_PORT (default 4810), data in ERP_DATA.
import path from 'node:path';
import { openDb, DATA_DIR } from './db.js';
import { startWorker } from './core.js';
import { createApp } from './app.js';
import mountOrders from './routes_orders.js';
import mountContracts from './routes_contracts.js';
import mountFinance, { mountExport } from './routes_finance.js';
import mountComms from './routes_comms.js';
import mountCare from './routes_care.js';
import { startReminderWorker } from './reminders.js';
import { startBackupWorker } from './backup.js';

export const ROUTES = [mountOrders, mountContracts, mountFinance, mountComms, mountCare, mountExport];
if (process.argv[1] && path.resolve(process.argv[1]) === path.resolve(import.meta.dirname, 'index.js')) {
  const db = openDb(path.join(DATA_DIR, 'erp.db'));
  const app = createApp(db, ROUTES);
  startWorker(db);
  startReminderWorker(db);
  startBackupWorker(db);
  const port = Number(process.env.ERP_PORT || 4810);
  const host = process.env.ERP_HOST || '127.0.0.1';
  app.listen(port, host, () => console.log(`Docautomate ERP: http://${host === '0.0.0.0' ? '127.0.0.1' : host}:${port}  (данни: ${DATA_DIR})`));
}
