// Keep QR startup explicit even when expo-dev-client is installed.
const { spawnSync } = require('node:child_process');
const path = require('node:path');

function startArgs(app, args) {
  const port = app === 'marshal-app' ? '8082' : '8081';
  const result = ['start', ...args];
  if (!args.some(arg => ['--go', '-g', '--dev-client', '-d'].includes(arg))) result.push('--go');
  if (!args.some(arg => ['--lan', '--tunnel', '--localhost', '--host', '-m', '--offline'].includes(arg)
    || arg.startsWith('--host=') || arg.startsWith('--tunnel='))) result.push('--lan');
  if (!args.some(arg => arg === '--port' || arg === '-p' || arg.startsWith('--port='))) result.push('--port', port);
  return result;
}

if (require.main === module) {
  const app = path.basename(process.cwd());
  if (!['reporter-app', 'marshal-app'].includes(app)) throw new Error('Run npm start inside a mobile app directory.');
  const args = startArgs(app, process.argv.slice(2));
  const cli = require.resolve('expo/bin/cli', { paths: [process.cwd()] });
  console.log(`${app}: ${args.includes('--go') ? 'Expo Go' : 'development build'}; scan this app's new QR.`);
  console.log('For a wrong LAN address set REACT_NATIVE_PACKAGER_HOSTNAME to the host Wi-Fi IPv4 address.');
  console.log('If the phone cannot reach Metro, see docs/runbooks/mobile-qr-startup.md.');
  const child = spawnSync(process.execPath, [cli, ...args], { stdio: 'inherit', env: process.env });
  if (child.error) throw child.error;
  process.exit(child.status ?? 1);
}
module.exports = { startArgs };
