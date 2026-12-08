const businessDateFormat = new Intl.DateTimeFormat('sv-SE', {
  timeZone: 'Asia/Tokyo',
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
})

export function businessDate(date: Date) {
  return businessDateFormat.format(date)
}
