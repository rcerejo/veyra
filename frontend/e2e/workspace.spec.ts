import AxeBuilder from '@axe-core/playwright'
import { expect, test, type Page } from '@playwright/test'

const PAGES = ['Overview', 'Ask Veyra', 'Saved', 'Product Analytics', 'Experimentation Lab', 'Investigations', 'Schema Explorer', 'Settings']
const customers = 'customer_id,country\n1,US\n2,CA\n3,US\n'
const orders = 'order_id,customer_id,total,ordered_at\n1,1,$10.50,2025-01-05\n2,1,$20,2025-02-05\n3,2,$5,2025-02-06\n'
const csv = (name: string, text: string) => ({ name, mimeType: 'text/csv', buffer: Buffer.from(text) })

async function ask(page: Page, question: string) {
  await page.getByRole('textbox', { name: 'Question', exact: true }).fill(question)
  await page.getByRole('button', { name: 'Ask', exact: true }).click()
  await expect(page.getByRole('heading', { name: question })).toBeVisible()
}

test('every page opens without errors or accessibility problems', async ({ page }) => {
  const problems: string[] = []
  page.on('pageerror', error => problems.push(String(error)))
  page.on('response', response => { if (response.status() >= 500) problems.push(`${response.status()} ${response.url()}`) })
  for (const width of [1280, 390]) {
    await page.setViewportSize({ width, height: 850 })
    for (const name of PAGES) {
      await page.goto(`/#${name.toLowerCase().replaceAll(' ', '-')}`)
      await expect(page).toHaveTitle(`${name} · Veyra`)
      await expect(page.locator('main h1').first()).toBeVisible()
      await page.waitForLoadState('networkidle')
      const { violations } = await new AxeBuilder({ page }).analyze()
      expect(violations.map(item => `${name} ${width}: ${item.id} ${item.nodes[0].target}`)).toEqual([])
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `${name} scrolls sideways at ${width}`).toBe(true)
    }
  }
  expect(problems).toEqual([])
})

test('a spreadsheet becomes answers that can be saved and refreshed', async ({ page }) => {
  page.on('dialog', dialog => void dialog.accept())
  await page.goto('/#settings')
  await expect(page.getByText('Connected', { exact: true })).toBeVisible()
  await page.getByLabel('Data files').setInputFiles([csv('customers.csv', customers), csv('orders.csv', orders)])
  await expect(page.getByText('Linked orders.customer_id to customers.')).toBeVisible()
  await page.getByRole('button', { name: 'Connect', exact: true }).click()
  await expect(page.getByText('Connected to uploads/imported.db')).toBeVisible()

  await page.goto('/#ask-veyra')
  await ask(page, 'total by country')
  await expect(page.getByRole('columnheader', { name: 'Country' })).toBeVisible()
  await expect(page.getByRole('cell', { name: '30.5' })).toBeVisible()
  await ask(page, 'how many customers never ordered')
  await expect(page.getByText('1', { exact: true }).first()).toBeVisible()
  await ask(page, 'total in January')
  await expect(page.getByText('January 2025, the only one in this data')).toBeVisible()
  await ask(page, 'what is the total')
  await expect(page.getByText('35.5', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Save', exact: true }).click()
  await expect(page.getByText('Saved', { exact: true }).last()).toBeVisible()

  // A newer copy keeps the saved question, which follows the new data.
  await page.goto('/#settings')
  const chooser = page.waitForEvent('filechooser')
  await page.getByRole('button', { name: 'Replace the data in uploads/imported.db' }).click()
  await (await chooser).setFiles([csv('customers.csv', customers), csv('orders.csv', orders + '4,3,$100,2025-03-01\n')])
  await expect(page.getByText('Replaced the data in uploads/imported.db.')).toBeVisible()
  await page.goto('/#saved')
  await expect(page.getByText('135.5', { exact: true })).toBeVisible()
})

test('a defined metric is used, shown and followed up', async ({ page }) => {
  page.on('dialog', dialog => void dialog.accept())
  await page.goto('/#settings')
  await page.getByLabel('Data files').setInputFiles([csv('customers.csv', customers), csv('orders.csv', orders)])
  await expect(page.getByText('Linked orders.customer_id to customers.')).toBeVisible()
  await page.getByRole('button', { name: 'Connect', exact: true }).first().click()
  await expect(page.getByText('Connected to uploads/')).toBeVisible()
  await page.goto('/#schema-explorer')
  await page.getByRole('button', { name: 'Define a metric' }).click()
  await page.getByLabel('Name', { exact: true }).fill('Takings')
  await page.getByRole('combobox', { name: 'Table', exact: true }).selectOption('orders')
  await page.getByRole('combobox', { name: 'Column', exact: true }).selectOption('total')
  await page.getByRole('combobox', { name: 'Date used for periods' }).selectOption('ordered_at')
  await page.getByRole('combobox', { name: 'Leave out rows where' }).selectOption('customer_id')
  await page.getByLabel('is one of').fill('2')
  const { violations } = await new AxeBuilder({ page }).analyze()
  expect(violations.map(item => `${item.id} ${item.nodes[0].target}`)).toEqual([])
  await page.getByRole('button', { name: 'Save metric' }).click()
  await expect(page.getByText('Orders.total added up, without customer_id = 2')).toBeVisible()

  await page.goto('/#ask-veyra')
  await ask(page, 'Takings in February 2025')
  await expect(page.getByText('Takings in February 2025: 20')).toBeVisible()
  await expect(page.getByText('without customer_id = 2')).toBeVisible()
  await page.getByLabel('Follow-up question').fill('and in January?')
  await page.getByRole('button', { name: 'Follow up' }).click()
  await expect(page.getByText('Takings in January 2025: 10.5')).toBeVisible()
  await expect(page.getByText('Builds on: Takings in February 2025')).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Takings in February 2025' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Save', exact: true })).toHaveCount(0)
  const answered = await new AxeBuilder({ page }).analyze()
  expect(answered.violations.map(item => `${item.id} ${item.nodes[0].target} ${item.nodes[0].any[0]?.message}`)).toEqual([])
  await page.getByRole('button', { name: 'Start fresh' }).click()
  await expect(page.getByLabel('Follow-up question')).toHaveCount(0)
})

test('a doubtful reading is checked before the figure is shown', async ({ page }) => {
  page.on('dialog', dialog => void dialog.accept())
  await page.goto('/#settings')
  await page.getByLabel('Data files').setInputFiles([csv('customers.csv', customers), csv('orders.csv', orders)])
  await expect(page.getByText('Linked orders.customer_id to customers.')).toBeVisible()
  await page.getByRole('button', { name: 'Connect', exact: true }).first().click()
  await expect(page.getByText('Connected to uploads/')).toBeVisible()

  await page.goto('/#ask-veyra')
  await ask(page, 'total by country')
  await expect(page.getByText('Read as: Total for each country, all dates.')).toBeVisible()
  await expect(page.getByRole('cell', { name: '30.5' })).toBeVisible()

  const doubtful = 'how many countries do we sell in'
  const box = page.getByRole('textbox', { name: 'Question', exact: true })
  await box.fill(doubtful)
  await page.getByRole('button', { name: 'Ask', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Check how this was read' })).toBeVisible()
  await expect(page.getByText('Number of different countries, all dates.')).toBeVisible()
  await expect(page.getByText('Nothing in this answer stands for "sell".')).toBeVisible()
  await expect(page.getByText('How this was worked out')).toHaveCount(0)
  await expect(page.getByLabel('Follow-up question')).toHaveCount(0)
  const { violations } = await new AxeBuilder({ page }).analyze()
  expect(violations.map(item => `${item.id} ${item.nodes[0].target} ${item.nodes[0].any[0]?.message}`)).toEqual([])
  await page.getByRole('button', { name: 'Reword it' }).click()
  await expect(box).toBeFocused()
  await page.getByRole('button', { name: 'That is right, show the answer' }).click()
  await expect(page.getByRole('region', { name: 'Answer' })).toBeFocused()
  await expect(page.getByText('How this was worked out')).toBeVisible()

  // The same question does not ask twice.
  await ask(page, doubtful)
  await expect(page.getByRole('heading', { name: 'Check how this was read' })).toHaveCount(0)
})

test('an unclear question asks, and points to the right page', async ({ page }) => {
  await page.goto('/#ask-veyra')
  await page.getByRole('textbox', { name: 'Question', exact: true }).fill('What is our retention?')
  await page.getByRole('textbox', { name: 'Question', exact: true }).press('Enter')
  await page.getByRole('button', { name: 'Open Product Analytics' }).click()
  await expect(page).toHaveURL(/#product-analytics/)
})

test('a page opened before the server is up recovers by itself', async ({ page }) => {
  let up = false
  await page.route('**/api/**', route => up ? route.continue() : route.fulfill({ status: 500, body: '' }))
  await page.goto('/#ask-veyra')
  await expect(page.getByText('This page keeps trying.')).toBeVisible()
  await page.getByRole('textbox', { name: 'Question', exact: true }).fill('how many users are there')
  await page.getByRole('button', { name: 'Ask', exact: true }).click()
  await expect(page.getByText('Wait a few seconds and try again.')).toBeVisible()
  up = true
  await expect(page.getByText('This page keeps trying.')).toHaveCount(0)
  await expect(page.getByRole('textbox', { name: 'Question', exact: true })).toHaveValue('how many users are there')
  await page.getByRole('button', { name: 'Ask', exact: true }).click()
  await expect(page.getByRole('region', { name: 'Answer' })).toBeVisible()
})
