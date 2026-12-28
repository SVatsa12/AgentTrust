import assert from 'node:assert/strict'
import fs from 'node:fs/promises'
import { chromium } from 'playwright'

const bootstrap = process.env.DASHBOARD_TEST_BOOTSTRAP
const origin = bootstrap ? new URL(bootstrap).origin : process.env.DASHBOARD_TEST_URL || 'http://127.0.0.1:5173'
const token = process.env.OPERATOR_TOKEN
const agentCount = Number(process.env.DASHBOARD_TEST_AGENTS || 3)
assert(bootstrap || token, 'Supply the isolated demo launcher link or set OPERATOR_TOKEN for manual sign-in.')
const browser = await chromium.launch({
  channel: process.env.DASHBOARD_BROWSER_CHANNEL || 'chrome',
  headless: true,
})
const errors = []
const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } })
page.on('pageerror', error => errors.push(error.message))
const nav = name => page.getByRole('navigation').getByRole('button', { name, exact: true })
const named = name => page.getByRole('button', { name, exact: true })
async function confirmation(label) {
  const modal = page.getByRole('dialog')
  await modal.getByLabel('Reason for audit log').fill('Isolated dashboard smoke test')
  await modal.getByRole('button', { name: label, exact: true }).click()
  await modal.waitFor({ state: 'hidden' })
}
async function noHorizontalOverflow() {
  assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), 'Page overflows viewport')
}
async function graphFits() {
  await page.waitForFunction(() => {
    const graph = document.querySelector('.graph')?.getBoundingClientRect()
    const nodes = Array.from(document.querySelectorAll('.react-flow__node'))
    return graph && nodes.length === 3 && nodes.every(node => {
      const box = node.getBoundingClientRect()
      return box.left >= graph.left + 4 && box.right <= graph.right - 4 &&
        box.top >= graph.top + 4 && box.bottom <= graph.bottom - 25
    })
  })
}
try {
  await page.goto(bootstrap ?? origin)
  if (bootstrap) {
    await page.getByRole('heading', { name: 'Live Run', exact: true }).waitFor()
    assert.equal(new URL(page.url()).hash, '')
    await page.reload()
  } else {
    await page.getByRole('button', { name: 'Use a recovery token instead', exact: true }).click()
    await page.getByLabel('Recovery token').fill('invalid-test-token')
    await named('Connect with recovery token').click()
    await page.getByRole('alert').filter({hasText:'Operator authentication required'}).waitFor()
    await page.getByLabel('Recovery token').fill(token)
    await named('Connect with recovery token').click()
  }
  await page.getByRole('heading', { name: 'Live Run', exact: true }).waitFor()
  await page.getByRole('heading', { name: 'Independent validation' }).waitFor()
  await page.getByText('Network running', { exact: true }).waitFor()
  await noHorizontalOverflow()
  assert.equal(await page.evaluate(() => localStorage.length + sessionStorage.length), 0)

  await page.getByLabel('Synthetic case').selectOption('case-a')
  await named('Start workflow').click()
  await page.getByRole('button', { name: 'Cancel workflow', exact:true }).waitFor()
  await page.getByRole('heading', { name: 'Verified final report' }).waitFor({ timeout: 30000 })
  assert.equal(await page.locator('.check-result').getByText('PASS', { exact:true }).count(), 8)
  assert.equal(await page.locator('.run-strip').getByText('Completed', { exact:true }).count(), 1)
  assert.equal(await named('Cancel workflow').count(), 0)
  await page.getByRole('button', {name:/Discovery.*Decision/}).click()
  await page.locator('.pipeline-inspector summary').first().click()
  await page.locator('.candidate-list').first().waitFor()
  await page.getByRole('columnheader', {name:'Reputation at selection'}).waitFor()
  const openDecision = page.locator('.pipeline-inspector details[open]')
  await openDecision.getByText('Discovery requester', {exact:true}).waitFor()
  await openDecision.getByText('Selected candidate', {exact:true}).waitFor()
  const chosen = page.locator('.candidate-list tbody tr').filter({has: page.getByText('Selected', {exact:true})}).first()
  await chosen.getByRole('cell', {name:'50', exact:true}).waitFor()
  await page.locator('.candidate-list').getByText('Excluded', {exact: true}).first().waitFor()
  await page.locator('.candidate-list').getByText('Capability mismatch', {exact: false}).first().waitFor()
  await page.getByRole('button', {name:/Discovery.*Decision/}).click()
  await page.locator('.pipeline-steps').getByRole('button', {name:/Planner intake/}).click()
  await page.getByText('Recorded execution mode: Deterministic', {exact:true}).waitFor()
  await page.getByText('Aurora ranks first at 50.00%.', { exact: true }).waitFor()
  await page.getByText('Independent validation passed · Reviewer verdict: Accept').waitFor()
  await page.getByText('doc-case-a-aurora', { exact:true }).waitFor()
  if (process.env.DASHBOARD_SCREENSHOT_DIR) {
    await fs.mkdir(process.env.DASHBOARD_SCREENSHOT_DIR, {recursive:true})
    await page.locator('section').filter({has:page.getByRole('heading', {name:'Verified final report', exact:true})})
      .screenshot({path: process.env.DASHBOARD_SCREENSHOT_DIR + '/verified-report.png', animations:'disabled'})
  }
  if (process.env.DASHBOARD_SCREENSHOT_DIR) {
    await page.evaluate(() => window.scrollTo(0, 0))
    await page.screenshot({path: process.env.DASHBOARD_SCREENSHOT_DIR + '/live-run-desktop.png', fullPage:true, animations:'disabled'})
    await page.setViewportSize({ width: 1180, height: 820 })
    await noHorizontalOverflow()
    await page.screenshot({path: process.env.DASHBOARD_SCREENSHOT_DIR + '/live-run-laptop.png', fullPage:true, animations:'disabled'})
  }
  await named('Start workflow').click()
  await page.locator('.reputation-receipts summary').filter({hasText:'55 → 55 (+0)'}).nth(2).waitFor({timeout:30000})
  assert.equal(await page.locator('.reputation-receipts summary').filter({hasText:'Reward already earned'}).count(), 3)
  await page.locator('.reputation-receipts summary').filter({hasText:'Reward already earned'}).first().click()
  await page.locator('.reputation-receipts pre:visible').getByText(/validation_id/).waitFor()
  await nav('Agent Directory').click()
  await page.locator('.react-flow__edge').first().waitFor()
  assert.equal(await page.locator('.react-flow__node').count(), agentCount)
  assert.equal(await page.locator('.react-flow__edge').count(), 2)
  await noHorizontalOverflow()
  if (agentCount === 3) await graphFits()
  await page.locator('tr').filter({hasText:'Planner'}).getByRole('cell', {name:'55', exact:true}).waitFor()
  await page.getByText('50 → 55 (+5)', {exact:true}).waitFor()
  await page.getByText('55 → 55 (+0)', {exact:true}).waitFor()
  await page.getByRole('heading', {name:'Agent inspector'}).waitFor()
  await page.getByText('Public-key fingerprint', {exact:true}).click()
  await page.getByText(/shortened agent ID is the prefix/).waitFor()
  for (const [label, count] of [['Total validated tasks', '2'], ['Reward-eligible completed work', '1'], ['Duplicate rewards prevented', '1']]) {
    await page.locator('.profile-score > div').filter({hasText:label}).getByText(count, {exact:true}).waitFor()
  }
  if (process.env.DASHBOARD_SCREENSHOT_DIR) {
    await page.screenshot({path: process.env.DASHBOARD_SCREENSHOT_DIR + '/agent-directory.png', fullPage:true, animations:'disabled'})
  }
  await named('Suspend agent').click()
  await confirmation('Suspend agent')
  await named('Restore agent').waitFor()
  await named('Restore agent').click()
  await confirmation('Restore agent')
  await named('Suspend agent').waitFor()

  await nav('Live Run').click()
  await page.getByLabel('Synthetic case').selectOption('case-b')
  await named('Start workflow').click()
  await named('Cancel workflow').click()
  await confirmation('Cancel workflow')
  await page.getByRole('status').filter({hasText:/Cancelled · audit event/}).waitFor()
  await page.locator('.validation-gate').getByText('Run cancelled', {exact:true}).waitFor()
  assert.equal(await page.locator('.check-result').getByText('FAIL', {exact:true}).count(),0)
  await named('Start workflow').click()
  await named('Cancel workflow').waitFor()
  await named('Emergency stop').click()
  await confirmation('Emergency stop')
  await page.getByText('Network stopped', {exact:true}).waitFor()
  await page.getByText(/Emergency stop active · epoch 1/).waitFor()
  await page.getByText(/Emergency-stop event #\d+/).waitFor()
  await page.getByText('Network stopped. Resume the network to start work.', {exact:true}).waitFor()
  await page.getByText('Workflows cancelled by this stop', {exact:true}).waitFor()
  await page.locator('.emergency-banner').getByRole('button').first().click()
  await page.locator('.validation-gate').getByText('Run cancelled', {exact:true}).waitFor()
  assert(await named('Start workflow').isDisabled())
  await named('Resume network').click()
  await confirmation('Resume network')
  await page.getByText('Network running', {exact:true}).waitFor()
  await named('Start workflow').click()
  await page.getByText('Cedar ranks first at 57.97%.', {exact:true}).waitFor({timeout:30000})
  await nav('Agent Directory').click()
  await page.locator('tr').filter({hasText:'Planner'}).getByRole('cell', {name:'60', exact:true}).waitFor()

  await nav('Attack Arena').click()
  await page.getByRole('heading', {name:'Recorded Security Verification', exact:true}).waitFor()
  await page.getByText('HTTP 201 — Artifact received', {exact:true}).first().waitFor()
  assert.equal(await page.getByText('Publication blocked', {exact:true}).count(), 2)
  assert.equal(await page.getByText('Recorded discovery selection', {exact:true}).count(), 2)
  await page.getByRole('heading', {name:/Scenario A: Incorrect research with correct Reviewer rejection/}).waitFor()
  await page.getByRole('heading', {name:/Scenario B: Incorrect research with incorrect Reviewer approval/}).waitFor()
  await page.getByRole('heading', {name:'Legitimate feedback control'}).waitFor()
  await page.getByText('Late submission rejected · HTTP 409', {exact:true}).waitFor()
  assert.equal(await page.getByText('Defense passed', {exact:true}).count(),3)
  assert.equal(await page.locator('.score-change').getByText('50 → 50', {exact:true}).count(),2)
  if (process.env.DASHBOARD_SCREENSHOT_DIR) {
    await page.screenshot({path: process.env.DASHBOARD_SCREENSHOT_DIR + '/attack-arena.png', fullPage:true, animations:'disabled'})
  }
  await page.getByLabel('Type').selectOption('control')
  await page.getByRole('button').filter({hasText:'Network resumed'}).first().click()
  await page.getByRole('heading', {name:/Event #/}).waitFor()
  await page.route('**/api/**', route => route.abort('internetdisconnected'))
  await page.getByRole('alert').filter({hasText:'Showing last confirmed data'}).waitFor()
  assert(await named('Emergency stop').isDisabled())
  await page.unroute('**/api/**')
  await named('Retry').click()
  await page.getByText('Network running', {exact:true}).waitFor()
  await noHorizontalOverflow()
  await page.setViewportSize({width:390, height:850})
  await noHorizontalOverflow()
  await named('Sign out').click()
  await page.getByRole('heading', {name:'Welcome to AgentTrust'}).waitFor()
  assert.deepEqual(errors, [])
  console.log('Dashboard smoke passed: sign-in, Case A and B, duplicate receipts, ranking, execution mode, controls, recorded and live evidence, and responsive layout.')
} finally {
  await browser.close()
}
