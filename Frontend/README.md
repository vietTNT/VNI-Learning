# VNI-LEARNING Frontend

## Cài đặt và chạy local

Yêu cầu Node.js 22 và npm. Từ thư mục `Frontend`:

```powershell
npm ci
Copy-Item .env.example .env
npm run dev
```

`VITE_API_BASE_URL` phải trỏ tới API và kết thúc bằng `/api`, ví dụ `http://127.0.0.1:8000/api`. `VITE_GOOGLE_CLIENT_ID` là client ID công khai; không đặt API key, database password hay secret backend trong biến `VITE_*`.

## Test và build

```powershell
npm test
npm run lint
npm run build
```

Build production nằm trong `dist/`. Script build tự quét bundle để ngăn các secret backend phổ biến lọt vào artifact.

## Production

Tạo `.env.production` (Git ignore) với URL HTTPS thật:

```dotenv
VITE_API_BASE_URL=https://api.example.com/api
VITE_GOOGLE_CLIENT_ID=replace-with-production-google-client-id
```

Sau đó chạy `npm ci` và `npm run build`, triển khai nguyên thư mục `dist/` lên static host. Cấu hình SPA fallback về `index.html` cho các route như `/community`, `/dashboard` và `/study`. Backend phải cho phép đúng origin frontend qua `CORS_ALLOWED_ORIGINS` và `CSRF_TRUSTED_ORIGINS`.
