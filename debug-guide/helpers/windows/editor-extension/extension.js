'use strict';
const vscode = require('vscode');
const { execFile } = require('child_process');
const path = require('path');
const fs = require('fs');

let rerunning = false;

function completion(event, matches, description) {
  let subscription, timer;
  const promise = new Promise((resolve, reject) => {
    subscription = event(value => {
      if (matches(value)) { clearTimeout(timer); subscription.dispose(); resolve(value); }
    });
    timer = setTimeout(() => { subscription.dispose(); reject(new Error(description + ' did not finish.')); }, 180000);
  });
  return { promise, dispose() { clearTimeout(timer); subscription.dispose(); } };
}

async function rerunSelected(options) {
  if (rerunning) return;
  if (!vscode.workspace.getConfiguration('oakestra').get('developmentWorkspace', false)) {
    throw new Error('Open the project with Develop.ps1 first.');
  }
  rerunning = true;
  try {
    let selected;
    if (options && options.configurationName !== undefined) {
      const configurations = vscode.workspace.getConfiguration('launch').get('configurations', []);
      selected = configurations.find(c => c.name === options.configurationName && c.name.startsWith('OAK:'));
      if (!selected) throw new Error('Choose an OAK profile from this workspace.');
    }
    if (!await vscode.workspace.saveAll(false)) throw new Error('Save the changed files before running again.');
    let session = vscode.debug.activeDebugSession;
    while (session && session.parentSession) session = session.parentSession;
    if (session) {
      if (!session.name.startsWith('OAK:')) throw new Error('Stop the current non-Oakestra debugger first.');
      const ended = completion(vscode.debug.onDidTerminateDebugSession, s => s.id === session.id, 'Previous debug session');
      const label = session.configuration.postDebugTask;
      const cleanup = label ? completion(vscode.tasks.onDidEndTaskProcess, e => e.execution.task.name === label, 'Previous run cleanup') : null;
      try {
        // Session end and cleanup are the completion signals. Some noDebug
        // adapters finish both but leave stopDebugging's acknowledgement pending.
        // Observe all failures, without making that acknowledgement a third gate.
        const completed = Promise.all([
          ended.promise,
          cleanup ? cleanup.promise : Promise.resolve(null)
        ]);
        const stop = Promise.resolve().then(() => vscode.debug.stopDebugging(session));
        const [, cleanupResult] = await Promise.race([completed, stop.then(() => completed)]);
        if (cleanupResult && cleanupResult.exitCode !== 0) {
          throw new Error('The previous run cleanup failed. Check its task terminal before running again.');
        }
      } finally { ended.dispose(); if (cleanup) cleanup.dispose(); }
    }
    // After the old session AND its postDebugTask finish, a fresh start runs
    // preLaunchTask again. A plain DAP restart can skip that deployment task.
    if (selected) return await vscode.debug.startDebugging(undefined, selected);
    return await vscode.commands.executeCommand('workbench.action.debug.start');
  } finally { rerunning = false; }
}

function activate(context) {
  context.subscriptions.push(vscode.commands.registerCommand('oakestra.rerunSelected', options =>
    vscode.window.withProgress({ location: vscode.ProgressLocation.Notification, title: 'OAK: rebuild and run selected profile' }, () => rerunSelected(options))
      .catch(error => { vscode.window.showErrorMessage('OAK rerun failed: ' + error.message); throw error; })));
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
