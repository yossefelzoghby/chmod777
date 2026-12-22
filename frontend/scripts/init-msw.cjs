const fs=require('node:fs');const path=require('node:path');
const pkg=path.dirname(require.resolve('msw/package.json'));
fs.mkdirSync('public',{recursive:true});
fs.copyFileSync(path.join(pkg,'lib','mockServiceWorker.js'),'public/mockServiceWorker.js');
console.log('MSW worker ready (non-interactive).');
