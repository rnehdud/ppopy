export const uvSlotDuration = 3 * 60 * 60_000;

export function isDaytimeUvSlot(time: number) {
  const kstHour = new Date(time + 9 * 60 * 60_000).getUTCHours();
  return time % uvSlotDuration === 0 && kstHour >= 6 && kstHour < 18;
}
