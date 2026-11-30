const {spawnSync} = require('node:child_process');

const python = process.platform === 'win32' ? 'python' : 'python3';
const result = spawnSync(python, ['generate-docs.py'], {cwd: __dirname, stdio: 'inherit'});
if (result.error) throw result.error;
process.exitCode = result.status ?? 1;
