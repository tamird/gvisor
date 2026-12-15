import { readFileSync } from 'node:fs';
import { createHash } from 'node:crypto';
import { resolve } from 'node:path';
import vm from 'node:vm';

const root = process.argv[2];
if (!root) throw new Error('Provide the directory containing app.js and the paired metadata.');
const bytes = {
  'app.js': readFileSync(resolve(root, 'app.js')),
  'registry.json': readFileSync(process.argv[4] ? resolve(process.argv[4]) : resolve(root, 'registry.json')),
  'github-status.json': readFileSync(process.argv[3] ? resolve(process.argv[3]) : resolve(root, 'github-status.json')),
};
const source = bytes['app.js'].toString();
if (!source.endsWith('start();\n')) throw new Error('Unexpected application entry point; review the validator binding.');
const context = vm.createContext({ URL });
vm.runInContext(readFileSync(resolve(root, "draft.js"), "utf8"), context, { filename: "draft.js" });
vm.runInContext(source.slice(0, -'start();\n'.length), context, { filename: 'app.js' });
context.candidateRegistry = JSON.parse(bytes['registry.json']);
context.candidateSnapshot = JSON.parse(bytes['github-status.json']);
vm.runInContext('validateRegistry(candidateRegistry, { authoring: true }); validateSnapshot(candidateSnapshot, candidateRegistry);', context);
for (const node of [...context.candidateRegistry.nodes, ...(context.candidateRegistry.investigations ?? [])]) {
  for (const field of ['contributorReview', 'additionalReviews']) {
    if (Object.hasOwn(node.followup ?? {}, field)) {
      throw new Error(`Move followup.${field} to the top-level record: ${node.id}`);
    }
  }
}
const nodes = vm.runInContext("registryNodes(candidateRegistry)", context);
const prURLs = new Set(nodes.filter(node => node.type === 'pr').map(node => node.url));
for (const node of nodes) {
  if (node.type === 'branch') {
    const publication = /^(?:Published|Delivered) as ([\w.-]+\/[\w.-]+)#(\d+)$/.exec(node.status);
    if (publication) {
      const url = `https://github.com/${publication[1]}/pull/${publication[2]}`;
      if (!prURLs.has(url)) throw new Error(`Register the published PR for ${node.id}: ${url}`);
    }
  }
  context.node = node;
  if (vm.runInContext("trackerMaintenance(node)", context) &&
      [node.contributorReview, ...(node.additionalReviews || [])].some(item => item?.status === "pending")) {
    throw new Error(`Record tracker maintenance as agent work: ${node.id}`);
  }
  for (const decision of [node.contributorReview, ...(node.additionalReviews || [])]) {
    if (decision?.status !== 'pending') continue;
    if (node.type === 'branch' && [undefined, 'proposal'].includes(decision.kind) &&
        (node.head !== decision.head || node.url !== decision.url)) {
      throw new Error(`Link the proposal and its card to the same validated revision: ${node.id}`);
    }
    context.node = node;
    context.decision = decision;
    if (vm.runInContext('alreadyReviewed(node, decision)', context)) {
      throw new Error(`Already reviewed: ${node.id} at ${decision.head || decision.url}`);
    }
    if (vm.runInContext('proposalNeedsComparison(node, decision, candidateSnapshot.prs, candidateRegistry.meta.repo, candidateSnapshot.publishedDecisions?.[node.id])', context) &&
        !vm.runInContext('refinementComparison(node, decision)', context)) {
      throw new Error(`Missing range-diff for revised proposal: ${node.id} at ${decision.head}`);
    }
  }
}
console.log(JSON.stringify({
  status: 'PASS', validator: 'Unmodified app.js validateRegistry and validateSnapshot',
  registryDate: context.candidateRegistry.meta.updatedAt, snapshotAt: context.candidateSnapshot.checkedAt,
  inputs: Object.fromEntries(Object.entries(bytes).map(([name, body]) => [name, { bytes: body.length, sha256: createHash('sha256').update(body).digest('hex') }])),
}));
