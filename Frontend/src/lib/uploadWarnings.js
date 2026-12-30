export function getUploadWarning(responseData) {
  const warnings = []
  if (responseData?.content_truncated) {
    warnings.push('Nội dung quá dài nên đã được cắt bớt trước khi tạo flashcard.')
  }
  if (responseData?.skipped_ai_sources) {
    warnings.push(`${responseData.skipped_ai_sources} nguồn không đọc được đã được bỏ qua; các thẻ hợp lệ vẫn được giữ lại.`)
  }
  return warnings.length ? warnings.join('\n') : null
}
