import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { chromium, expect } from 'playwright/test'

const origin = process.env.DASHBOARD_TEST_URL || 'http://127.0.0.1:8000'
const model = process.env.DASHBOARD_TEST_MODEL ?? 'qwen3:4b'
const browser = await chromium.launch({ channel: 'chrome', headless: true })
const runTag = randomUUID().slice(0, 8)
const password = `Demo!${randomUUID()}3a`
const button = (page, name) => page.getByRole('button', { name, exact: true })
const heading = (page, name) => page.getByRole('heading', { name, exact: true })
const nav = (page, name) => page.getByRole('navigation').getByRole('button', { name, exact: true })

async function control(page, name) {
  await button(page, name).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByLabel('Reason for audit log').fill('Local demo access browser verification')
  const response = page.waitForResponse(r => r.url().includes('/api/admin/') && r.request().method() === 'POST')
  await button(dialog, name).click()
  assert.equal((await response).status(), 200)
  await dialog.waitFor({ state: 'hidden' })
}

async function fetchJson(page, path) {
  const response = await page.request.get(origin + '/api' + path)
  assert.equal(response.status(), 200, path)
  return response.json()
}

async function readEvents(page, afterId = 0) {
  const result = []
  for (;;) {
    const batch = await fetchJson(page, '/events?after_id=' + afterId)
    result.push(...batch)
    if (batch.length < 200) return result
    afterId = batch.at(-1).id
  }
}

try {
  const anonymous = await browser.newContext()
  for (const path of ['/admin/dashboard', '/events', '/operator/session']) {
    assert.equal((await anonymous.request.get(origin + '/api' + path)).status(), 401)
  }
  assert.equal((await anonymous.request.post(origin + '/api/runs', {
    data: { case_id: 'case-a', dataset_version: 'v1' },
  })).status(), 401)
  await anonymous.close()

  for (const [index, caseId] of ['case-a', 'case-b'].entries()) {
    const context = await browser.newContext()
    const page = await context.newPage()
    const name = `Demo Researcher ${index + 1} ${runTag}`
    const email = `demo-${runTag}-${index}@example.com`
    await page.goto(origin)
    await button(page, 'Create account').click()
    await page.getByLabel('Full name').fill(name)
    await page.getByLabel('Email address').fill(email)
    await page.locator('#register-password').fill(password)
    await page.locator('#register-confirm').fill(password)
    await button(page, 'Create account').click()
    await heading(page, 'Live Run').waitFor()
    await button(page, 'Sign out').click()
    await heading(page, 'Welcome to AgentTrust').waitFor()
    assert.equal((await page.request.get(origin + '/api/admin/dashboard')).status(), 401)
    await page.getByLabel('Email or username').fill(email)
    await page.locator('#operator-password').fill(password)
    await button(page, 'Sign in').click()
    await page.getByText(name, { exact: true }).waitFor()
    const { user } = await fetchJson(page, '/operator/session')
    assert.equal(user.role, 'user')
    assert.equal(user.can_control_demo, true)

    await nav(page, 'Attack Arena').click()
    await heading(page, 'Attack Arena').waitFor()
    await nav(page, 'Agent Directory').click()
    await heading(page, 'Agent inspector').waitFor()
    await control(page, 'Suspend agent')
    await control(page, 'Restore agent')
    await nav(page, 'Live Run').click()
    await control(page, 'Emergency stop')
    await expect(button(page, 'Start workflow')).toBeDisabled()
    await control(page, 'Resume network')
    await expect.poll(async () => (await fetchJson(page, '/admin/dashboard')).agents.filter(a => a.available).length).toBe(6)
    const cursor = (await readEvents(page)).at(-1)?.id ?? 0

    await page.getByLabel('Synthetic case for the next workflow').selectOption(caseId)
    const creation = page.waitForResponse(r => r.url() === origin + '/api/runs' && r.request().method() === 'POST')
    await button(page, 'Start workflow').click()
    const created = await creation
    assert.equal(created.status(), 201)
    const { id } = await created.json()
    console.log(`${name} started ${id} (HTTP 201)`)
    await heading(page, 'Verified final report').waitFor({ timeout: 240000 })
    assert.equal(await page.locator('.check-result').getByText('PASS', { exact: true }).count(), 8)
    const run = await fetchJson(page, '/runs/' + id)
    assert.equal(run.status, 'completed')
    assert.equal(run.stages.filter(stage => stage.status === 'validated').length, 3)
    assert(run.validations.every(item => item.passed))
    assert.notEqual(run.stages.find(stage => stage.role === 'research').assignee_id,
      run.stages.find(stage => stage.role === 'review').assignee_id)
    assert.equal(run.report.validation, 'passed')
    const snapshot = await fetchJson(page, '/admin/dashboard')
    assert.equal(snapshot.runs.find(item => item.id === id).owner_user_id, user.id)
    assert((await fetchJson(page, '/admin/dashboard/reputation?run_id=' + id)).length >= 3)
    if (model !== 'deterministic') {
      const events = await readEvents(page, cursor)
      const steps = events.filter(event => event.run_id === id && event.detail.code === 'STEP_EXECUTED').map(event => event.detail)
      assert.deepEqual(steps.map(step => step.step).sort(), ['extraction', 'planning', 'verification'])
      assert(steps.every(step => step.model === model && step.mode === 'llm' && step.attempts.at(-1).outcome === 'accepted'))
    }
    await button(page, 'Sign out').click()
    await heading(page, 'Welcome to AgentTrust').waitFor()
    await context.close()
    console.log(`${id} published with independent validation and reputation evidence${model !== 'deterministic' ? ` and three live ${model} steps` : ''}`)
  }
} finally {
  await browser.close()
}
