// Choosing an entry of an open select. The menu ignores the pointer until it has finished
// opening. A plain click() then retries and scrolls the page in between; the menu follows
// the page while the mouse is down, and the click lands on the list instead of the entry.
import { expect, type Page } from '@playwright/test'

export async function pickOption(page: Page, name: string): Promise<void> {
  const option = page.getByRole('option', { name })
  await expect(option).toHaveCSS('pointer-events', 'auto')
  await option.click()
}
