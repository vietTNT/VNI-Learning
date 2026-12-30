# Rollback checklist

## Kích hoạt

- [ ] Ghi nhận thời điểm, release lỗi, triệu chứng và người quyết định rollback.
- [ ] Dừng rollout; nếu cần, chuyển traffic về maintenance hoặc instance ổn định.
- [ ] Bảo toàn log/metrics nhưng không sao chép token, secret hay tài liệu người dùng.

## Ứng dụng

- [ ] Khôi phục backend về revision/artifact đã biết tốt.
- [ ] Khôi phục frontend bằng đúng artifact `dist/` trước đó.
- [ ] Khôi phục các biến môi trường đã thay đổi cùng release; không ghi đè secret ngoài phạm vi.
- [ ] Khởi động lại service và kiểm tra `/api/ai/health/`, auth, deck list và review flow.

## Database

- [ ] Không tự động chạy migration ngược khi chưa đọc `migrate --plan` và xác minh migration có thể đảo.
- [ ] Với migration chỉ thêm và tương thích ngược, ưu tiên giữ schema rồi rollback code.
- [ ] Với thay đổi dữ liệu phá hủy/không đảo được, dừng ghi và restore backup đã kiểm chứng.
- [ ] Ghi lại mọi dữ liệu phát sinh sau backup trước khi quyết định restore.

## Kết thúc

- [ ] Chạy smoke tests và theo dõi 4xx/5xx, latency, login/refresh, AI quota.
- [ ] Xác nhận version frontend/backend/database đang hoạt động.
- [ ] Lập incident note và chỉ triển khai lại sau khi fix đi qua đầy đủ CI.
