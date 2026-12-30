# Production checklist

## Trước triển khai

- [ ] CI xanh: backend tests, frontend tests, lint, build, deployment check và migration check.
- [ ] Release/commit cần triển khai đã được cố định; lưu lại artifact frontend tương ứng.
- [ ] Backup MySQL và thử khả năng restore trên môi trường tách biệt.
- [ ] Đọc migration bằng `python manage.py migrate --plan`; xác nhận tương thích ngược nếu rolling deploy.
- [ ] `.env` production được tạo từ `Backend/.env.production.example`, không còn placeholder.
- [ ] Secret, database password, Gemini key và JWT policy được quản lý ngoài Git.
- [ ] `ALLOWED_HOSTS`, CORS/CSRF origin và Google client ID khớp domain HTTPS thật.
- [ ] Ollama model cần dùng đã tồn tại trên host; không copy model vào repository/artifact.

## Triển khai backend

- [ ] Cài dependency từ lock/pin: `python -m pip install -r requirements.txt`.
- [ ] Đặt `DJANGO_SETTINGS_MODULE=backend_NQN.settings_production`.
- [ ] Chạy `python manage.py check --deploy` và xử lý mọi cảnh báo.
- [ ] Chạy `python manage.py migrate` rồi `python manage.py collectstatic --noinput`.
- [ ] Khởi động Waitress sau reverse proxy HTTPS; không dùng Django `runserver`.
- [ ] Xác minh `/api/ai/health/`, đăng nhập, refresh token và một request đọc deck.

## Triển khai frontend

- [ ] `VITE_API_BASE_URL` dùng HTTPS và không chứa secret.
- [ ] Chạy `npm ci`, `npm test`, `npm run lint`, `npm run build`.
- [ ] Triển khai đúng artifact `dist/` và bật SPA fallback về `index.html`.
- [ ] Smoke test login, dashboard, community, upload nhỏ và review card.

## Sau triển khai

- [ ] Theo dõi tỷ lệ 4xx/5xx, latency, 429/503 AI và log JSON đã redaction.
- [ ] Giữ backup cùng artifact/revision trước đó cho đến khi release ổn định.
