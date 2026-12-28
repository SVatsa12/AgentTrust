import assert from 'node:assert/strict'
import { chromium } from 'playwright'

const { RECOVERY_TEST_URL, RECOVERY_TEST_TOKEN, RECOVERY_TEST_RUN, RECOVERY_TEST_STATUS } = process.env
assert(RECOVERY_TEST_URL && RECOVERY_TEST_TOKEN && RECOVERY_TEST_RUN && RECOVERY_TEST_STATUS)
const browser = await chromium.launch({ channel: 'chrome', headless: true })
try {
  const page = await browser.newPage({ viewport: { width: 1440, height: 960 } })
  const errors = []
  page.on('pageerror', error => errors.push(error.message))
  await page.goto(RECOVERY_TEST_URL)
  await page.getByRole('button', { name: 'Use a recovery token instead', exact: true }).click()
  await page.getByLabel('Recovery token').fill(RECOVERY_TEST_TOKEN)
  await page.getByRole('button', { name: 'Connect with recovery token', exact: true }).click()
  const history = page.locator('section').filter({ has: page.getByRole('heading', { name: 'Recovery history', exact: true }) })
  await history.getByText(new RegExp(RECOVERY_TEST_RUN.slice(0, 8))).first().waitFor()
  await history.getByText(/Incorrect research|Heartbeat expired/).first().waitFor()
  const expected = RECOVERY_TEST_STATUS === 'completed' ? 'Recovered and verified'
    : RECOVERY_TEST_STATUS === 'cancelled' ? 'Emergency stopped' : 'Recovery budget exhausted'
  await history.getByText(new RegExp(expected, 'i')).first().waitFor()
  if (RECOVERY_TEST_STATUS === 'completed') {
    await page.getByRole('heading', { name: 'Verified final report', exact: true }).waitFor()
    const reassigned = history.locator('summary').filter({ hasText: 'Recovery reassigned' }).first()
    await reassigned.click()
    await history.getByText('Selected replacement', { exact: true }).first().waitFor()
    await history.getByText(/Replaces .*Attempt 1/).first().waitFor()
    await page.getByRole('heading', { name: 'Quarantined artifacts', exact: true }).waitFor()
  } else {
    assert.equal(await page.getByRole('heading', { name: 'Verified final report', exact: true }).count(), 0)
  }
  const nav = page.getByRole('navigation')
  await nav.getByRole('button', { name: 'Agent Directory' }).click()
  await page.getByRole('heading', { name: 'Agent inspector' }).waitFor()
  await page.getByRole('heading', { name: 'Recent assignments' }).waitFor()
  await nav.getByRole('button', { name: 'Attack Arena' }).click()
  await page.getByRole('heading', { name: 'Recorded autonomous recovery verification' }).waitFor()
  await page.getByText('Authenticated late submission · HTTP 409', { exact: true }).waitFor()
  for (const width of [1440, 1180]) {
    await page.setViewportSize({ width, height: 900 })
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1))
  }
  assert.deepEqual(errors, [])
  console.log('Chrome recovery passed for ' + RECOVERY_TEST_STATUS + ' at desktop and laptop widths.')
} finally {
  await browser.close()
}
