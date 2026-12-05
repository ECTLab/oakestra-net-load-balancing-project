'use strict';
const vscode = require('vscode');
const { execFile } = require('child_process');
const path = require('path');
const fs = require('fs');

function activate(context) {
  context.subscriptions.push(vscode.commands.registerCommand('oakestra.savedSshPasswords', () => new Promise((resolve, reject) => {
    const auth = path.join(process.env.LOCALAPPDATA || '', 'Oakestra', 'VSCode', 'Auth');
    let helper;
    try { helper = JSON.parse(fs.readFileSync(path.join(auth, 'transport.json'), 'utf8')).ssh; }
    catch (_) { reject(new Error('Run Develop.ps1 first.')); return; }
    execFile(helper, ['--password-map'], { windowsHide: true, timeout: 10000, maxBuffer: 65536 }, (error, stdout) => {
      if (error) { reject(new Error('Open the project with Develop.ps1 and set its saved passwords.')); return; }
      try {
        const passwords = JSON.parse(stdout);
        if (!Object.keys(passwords).length) throw new Error('No saved passwords');
        resolve(JSON.stringify(passwords));
      } catch (_) { reject(new Error('Saved Oakestra credentials are unavailable. Run Develop.ps1 again.')); }
    });
  })));
}
module.exports = { activate };
