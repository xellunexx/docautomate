// Operator-controlled access bootstrap. Nothing here runs automatically at startup.
// Usage:
//   node server/bootstrap-access.js --master ochak --firm ochak=SC,SM --firm worker1=SC --firm worker2=SM
// Optional: --file /path/to/erp.sqlite (otherwise ERP_DATA/default data path is used)
import { openDb, tx } from './db.js';
import { bootstrap } from './core.js';

const args = process.argv.slice(2);
const readValue = (name) => {
  const i = args.indexOf(name);
  return i >= 0 ? args[i + 1] : null;
};
const masterName = readValue('--master');
const file = readValue('--file');
if (!masterName || args.includes('--help') || args.includes('-h')) {
  console.log(`Operator-controlled firm bootstrap\n\nRequired:\n  --master <username>       designate exactly this existing user as master\n\nRepeatable:\n  --firm <user>=<SC,SM>     replace that user's firm grants with the listed firm codes\n\nOptional:\n  --file <sqlite-file>      database file override\n\nExample:\n  node server/bootstrap-access.js --master ochak --firm ochak=SC,SM --firm worker1=SC --firm worker2=SM`);
  process.exit(masterName ? 0 : 2);
}

const db = openDb(file);
bootstrap(db);
const out = { master: null, firms: [], users: [] };
tx(db, () => {
  out.firms = db.prepare('SELECT id, code, name FROM firms ORDER BY id').all();
  const firmByCode = new Map(out.firms.map(f => [f.code, f]));
  const master = db.prepare('SELECT * FROM users WHERE username = ?').get(masterName);
  if (!master) throw new Error(`user not found: ${masterName}`);
  db.prepare('UPDATE users SET is_master = 1 WHERE id = ?').run(master.id);
  out.master = { id: master.id, username: master.username };
  for (let i = 0; i < args.length; i++) {
    if (args[i] !== '--firm') continue;
    const spec = args[i + 1] || '';
    const [username, codesText] = spec.split('=');
    if (!username || !codesText) throw new Error(`bad --firm spec: ${spec}`);
    const user = db.prepare('SELECT * FROM users WHERE username = ?').get(username);
    if (!user) throw new Error(`user not found: ${username}`);
    const firmIds = [...new Set(codesText.split(',').map(x => x.trim()).filter(Boolean).map(code => {
      const f = firmByCode.get(code);
      if (!f) throw new Error(`unknown firm code: ${code}`);
      return f.id;
    }))];
    const before = db.prepare('SELECT firm_id FROM user_firms WHERE user_id = ?').all(user.id).map(r => r.firm_id);
    const ins = db.prepare("INSERT INTO user_firms(user_id, firm_id, granted_by, granted_at) VALUES (?,?,?,datetime('now')) ON CONFLICT(user_id, firm_id) DO NOTHING");
    for (const firmId of firmIds.filter(x => !before.includes(x))) ins.run(user.id, firmId, master.id);
    for (const firmId of before.filter(x => !firmIds.includes(x))) db.prepare('DELETE FROM user_firms WHERE user_id = ? AND firm_id = ?').run(user.id, firmId);
    db.prepare('UPDATE users SET primary_firm_id = ? WHERE id = ?').run(firmIds[0] ?? null, user.id);
    db.prepare('UPDATE sessions SET active_firm_id = NULL WHERE user_id = ? AND active_firm_id IS NOT NULL AND active_firm_id NOT IN (SELECT firm_id FROM user_firms WHERE user_id = ?)').run(user.id, user.id);
    out.users.push({ username, firm_ids: firmIds });
  }
});
console.log(JSON.stringify(out, null, 2));
db.close();
