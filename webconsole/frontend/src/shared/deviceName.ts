// How a device is shown to people: the name the owner typed, or a short ID when it has none.
import { tx } from './i18n'
import { store } from './store'

export const shortId = (id: string): string => (id.length > 8 ? `${id.slice(0, 8)}…` : id)

export function deviceName(id: string): string {
  for (const v of store.vehicles) for (const d of v.devices) if (d.device_id === id) return d.display_name || shortId(id)
  return shortId(id)
}

/** Choices for a select: the ID stays visible, because two devices may have the same name. */
export function deviceItems(ids: string[]): { title: string; value: string }[] {
  return ids.map((id) => {
    const name = deviceName(id)
    return { title: name === shortId(id) ? id : tx('common.joinNameId', { name, id: shortId(id) }), value: id }
  })
}
