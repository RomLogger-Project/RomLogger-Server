<script setup lang="ts">
// Leaflet map of the day's tracks. Every GNSS segment is its own polyline: segments and
// runs are never connected. Background tiles are loaded only when `tiles` is true (opt-in).
import { tx } from '@/shared/i18n'
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import L from 'leaflet'
import 'leaflet/dist/leaflet.css'
import type { Trip } from '@/shared/api'
import { kmh, nearestByPosition, tripColor } from '@/features/trips/track'
import { fmtDateTime, fmtNum } from '@/shared/time'

const props = defineProps<{ trips: Trip[]; tiles: boolean; tz: string; cursor: { lat: number; lon: number; color: string } | null }>()

const el = ref<HTMLDivElement | null>(null)
let map: L.Map | null = null
let tileLayer: L.TileLayer | null = null
let cursorMarker: L.CircleMarker | null = null
let ro: ResizeObserver | null = null
const tracks = L.layerGroup()

function pointInfo(p: [number, number, number, number | null]): HTMLElement {
  const d = document.createElement('div')
  const t = document.createElement('div'); t.textContent = fmtDateTime(p[2], props.tz)
  const s = document.createElement('div'); s.textContent = p[3] === null ? tx('trips.speedNone') : tx('trips.speedKmH', { kmh: fmtNum(kmh(p[3]), 1) })
  d.append(t, s)
  return d
}

function draw() {
  if (!map) return
  tracks.clearLayers()
  const bounds = L.latLngBounds([])
  props.trips.forEach((trip, i) => {
    const tr = trip.track
    if (!tr) return
    for (const seg of tr.segments) {
      if (!seg.length) continue
      const latlngs = seg.map((p) => L.latLng(p[0], p[1]))
      const pl = L.polyline(latlngs, { color: tripColor(i), weight: 4, opacity: 0.9 }).addTo(tracks)
      pl.on('click', (e: L.LeafletMouseEvent) => {
        const p = nearestByPosition(seg, e.latlng.lat, e.latlng.lng)
        if (p && map) L.popup({ closeButton: true }).setLatLng([p[0], p[1]]).setContent(pointInfo(p)).openOn(map)
      })
      bounds.extend(pl.getBounds())
    }
    const mark = (p: { lat: number; lon: number; t: number } | null, color: string, label: string) => {
      if (!p) return
      L.circleMarker([p.lat, p.lon], { radius: 7, color: '#fff', weight: 2, fillColor: color, fillOpacity: 1 })
        .bindTooltip(`${label} ${fmtDateTime(p.t, props.tz)}`).addTo(tracks)
    }
    mark(tr.start, '#2e7d32', tx('common.start'))
    mark(tr.end, '#d32f2f', tx('common.end'))
  })
  if (bounds.isValid()) map.fitBounds(bounds, { padding: [24, 24], maxZoom: 17 })
}

function applyTiles() {
  if (!map) return
  if (props.tiles && !tileLayer) {
    tileLayer = L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
      maxZoom: 19, attribution: '© OpenStreetMap contributors',
      // OSM tile policy requires a Referer; send only the origin, and only to the tile server.
      referrerPolicy: 'strict-origin-when-cross-origin',
    }).addTo(map)
  } else if (!props.tiles && tileLayer) {
    tileLayer.remove(); tileLayer = null
  }
}

function applyCursor() {
  if (!map) return
  const c = props.cursor
  if (!c) { cursorMarker?.remove(); cursorMarker = null; return }
  if (!cursorMarker) {
    cursorMarker = L.circleMarker([c.lat, c.lon], { radius: 8, color: '#111', weight: 2, fillColor: '#ffd33d', fillOpacity: 1, interactive: false }).addTo(map)
  } else cursorMarker.setLatLng([c.lat, c.lon])
}

onMounted(() => {
  if (!el.value) return
  map = L.map(el.value, { zoomControl: true, attributionControl: true, maxZoom: 19 })
  map.attributionControl.setPrefix(false)
  map.setView([35.68, 139.76], 5)
  tracks.addTo(map)
  applyTiles(); draw(); applyCursor()
  ro = new ResizeObserver(() => map?.invalidateSize())
  ro.observe(el.value)
})
onBeforeUnmount(() => { ro?.disconnect(); map?.remove(); map = null })

watch(() => props.trips, draw)
watch(() => props.tz, draw)
watch(() => props.tiles, applyTiles)
watch(() => props.cursor, applyCursor)
</script>

<template>
  <div class="trip-map-wrap" :class="{ 'trip-map-wrap--plain': !tiles }">
    <!-- No :class here: Vue would overwrite the classes Leaflet adds, and the map would no longer be clipped. -->
    <div ref="el" class="trip-map" data-test="trip-map" />
    <div v-if="!tiles" class="trip-map-notice text-caption" data-test="trip-map-notice">
      {{ tx('trips.turnOnBackgroundMapAbove') }}
    </div>
  </div>
</template>

<style scoped>
.trip-map-wrap { position: relative; }
.trip-map { height: 420px; width: 100%; border-radius: 4px; z-index: 0; }
.trip-map-wrap--plain .trip-map { background: rgba(var(--v-theme-on-surface), 0.06); }
.trip-map-notice { margin-top: 4px; color: rgba(var(--v-theme-on-surface), 0.7); }
@media (max-width: 600px) { .trip-map { height: 300px; } }
</style>
