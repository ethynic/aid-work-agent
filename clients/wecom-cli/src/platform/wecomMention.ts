/** Validate IDs without losing precision through a JS Number. */
export function isWecomMentionId(value: unknown): value is string {
  return typeof value === 'string' && value.trim() === value && /^[1-9][0-9]{0,19}$/.test(value) &&
    BigInt(value) <= 0xffffffffffffffffn
}

export function readWecomMentionIds(value: unknown): string[] | null {
  if (value === undefined) return []
  if (!Array.isArray(value) || value.length > 20) return null
  const ids: string[] = []
  for (const entry of value) {
    if (!entry || typeof entry !== 'object' || Object.keys(entry).length !== 1 || !isWecomMentionId(entry.user_id)) return null
    ids.push(entry.user_id)
  }
  return [...new Set(ids)]
}
