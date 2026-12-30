export function getAnswerLayout(choices = [], questionType = '') {
  const texts = choices.map((choice) => String(choice?.text ?? choice ?? '').trim())
  const hasLongAnswer = texts.some((text) => text.length > 28 || text.includes('\n'))
  const compactJapaneseType = ['reading_multiple_choice', 'reading_to_kanji'].includes(questionType)
  return compactJapaneseType || !hasLongAnswer ? 'grid' : 'stack'
}
