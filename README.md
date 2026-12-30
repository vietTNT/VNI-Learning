<div align="center">
  <img src="Frontend/public/vni-learning-logo-192.png" alt="Biểu tượng VNI Learning" width="76" />
  <h1>VNI Learning</h1>
  <p><strong>Học từ vựng tiếng Nhật bằng flashcard, luyện đọc Kanji và ôn lại những câu đã làm sai.</strong></p>
  <p><a href="https://vni-learning.pages.dev/"><strong>Mở ứng dụng</strong></a> · <a href="https://vni-learning.pages.dev/community">Khám phá cộng đồng</a> · <a href="#giao-diện-trên-điện-thoại">Giao diện</a> · <a href="#kiến-trúc-và-mã-nguồn">Mã nguồn</a></p>
  <p>React 19 · Vite · Tailwind CSS · Django REST Framework · PostgreSQL</p>
</div>

![Thư viện cá nhân trên máy tính với bộ lọc cấp độ, tìm kiếm và sách Từ vựng JLPT N2](docs/screenshots/library.png)

## Từ một lần đọc nhầm đến một lượt ôn mới

Bạn nhìn thấy **届ける** (giao, chuyển tới) nhưng lại chọn **つづける**, cách đọc của **続ける** (tiếp tục). Sau khi nộp bài, bạn có thể đối chiếu câu trả lời với **とどける**, lọc riêng các câu sai rồi đưa chúng vào một phiên học mới.

VNI Learning kết nối ba bước đó trong cùng một ứng dụng. Người học tự xây dựng thư viện, luyện theo từng bộ thẻ và quyết định phần nào cần học lại dựa trên kết quả kiểm tra.

## Giao diện trên điện thoại

| 1. Chọn tài liệu | 2. Luyện cách đọc | 3. Tạo bài kiểm tra |
| :---: | :---: | :---: |
| ![Tìm sách và bộ thẻ công khai theo cấp độ](docs/screenshots/community.png) | ![Chọn cách đọc Hiragana cho từ 届ける](docs/screenshots/mobile.png) | ![Chọn phạm vi thẻ và số câu cần kiểm tra](docs/screenshots/setup.png) |
| Tìm sách hoặc bộ thẻ theo cấp độ JLPT. | Nghe phát âm và chọn cách đọc phù hợp. | Kiểm tra toàn bộ bộ thẻ hoặc tập trung vào phần chưa thuộc. |

### Xem kết quả và học lại

![Bài kiểm tra đạt 17 trên 20 câu, hiển thị kết quả theo dạng câu hỏi và đối chiếu đáp án](docs/screenshots/results.png)

Trong ví dụ trên, người học trả lời đúng **17/20 câu**. Hai trong ba câu sai thuộc dạng nhập đáp án. Nút **Làm lại câu sai** tạo một bài kiểm tra ngắn hơn. Nút **Học lại câu sai** đưa các thẻ đó về chế độ luyện tập.

*Ảnh chụp từ giao diện React của dự án với tài khoản và dữ liệu minh họa. Điểm số trong ảnh dùng để mô tả luồng học.*

## Chức năng

| Khu vực | Người dùng có thể làm gì? |
| --- | --- |
| **Thư viện** | Tạo sách, chọn ảnh bìa, sắp xếp bộ thẻ, tìm kiếm và lọc theo cấp độ. |
| **Biên soạn thẻ** | Nhập từng thẻ hoặc dán danh sách từ vựng, xem trước dữ liệu và sửa nội dung trước khi lưu. |
| **Học tiếng Nhật** | Lật thẻ, nghe phát âm trên trình duyệt hỗ trợ, luyện Kanji → Hiragana và Hiragana → Kanji. Khi một cách đọc có nhiều nghĩa, câu hỏi có thể kèm gợi ý để phân biệt. |
| **Kiểm tra** | Chọn số câu, chiều hỏi, độ khó và dạng trả lời. Ứng dụng tự lưu câu trả lời để người học tiếp tục bài đang làm. |
| **Cộng đồng** | Khám phá sách và bộ thẻ được chia sẻ. Chủ sở hữu có thể chuyển nội dung giữa công khai và riêng tư. |
| **Tài khoản và quản trị** | Đăng nhập bằng mật khẩu hoặc Google, quản lý hồ sơ và phiên đăng nhập. Quản trị viên có thể tra cứu người dùng và xem nhật ký thao tác. |
| **Tạo thẻ bằng AI** | Tải lên văn bản, PDF, DOCX hoặc ảnh. Backend xếp yêu cầu vào hàng đợi, xử lý tài liệu và lưu bộ thẻ. Tính năng này cần cấu hình nhà cung cấp AI và tiến trình xử lý nền. |

## Kiến trúc và mã nguồn

Giao diện React gọi API Django qua HTTPS. Django kiểm tra quyền truy cập, tạo câu hỏi và chấm bài. PostgreSQL lưu nội dung học và tiến độ, còn ảnh cùng tài liệu tải lên được lưu riêng trong Supabase Storage khi dùng cấu hình Render.

| Bài toán | Cách triển khai | Mã nguồn |
| --- | --- | --- |
| **Nhiều chữ Kanji có cùng cách đọc** | Kiểm tra dữ liệu từ điển và loại các lựa chọn trùng trước khi tạo câu hỏi. Khi cần thiết, hiển thị gợi ý nghĩa để người học có đủ dữ kiện. | [Tạo lựa chọn](Backend/api/services/hiragana_kanji_distractors.py) · [Phiên học](Backend/api/services/learn.py) |
| **Giữ bài làm khi tải lại trang** | Lưu câu trả lời theo từng câu, khôi phục bài nháp và trả kết quả chấm sau khi nộp bài. | [Giao diện làm bài](Frontend/src/components/TestSessionPage.jsx) · [Xử lý bài kiểm tra](Backend/api/services/test_mode.py) |
| **Tải thư viện theo nhu cầu** | Tách mã theo màn hình, phân trang, gộp các yêu cầu đọc trùng nhau và tải thêm khi cuộn. | [Điều hướng](Frontend/src/App.jsx) · [API client](Frontend/src/lib/api.js) · [Thư viện](Frontend/src/components/BookCollectionScreen.jsx) |
| **Bảo vệ phiên và tệp riêng tư** | Xoay vòng refresh token, vô hiệu hóa phiên theo phiên bản xác thực, dùng URL có thời hạn và kiểm tra quyền xem ảnh bìa. | [JWT](Backend/api/authentication.py) · [Lưu trữ](Backend/backend_NQN/supabase_storage.py) · [Ảnh bìa](Backend/api/storage.py) |
| **Xử lý tài liệu mất nhiều thời gian** | Tách yêu cầu tải tệp khỏi tiến trình tạo thẻ. Giao diện theo dõi trạng thái trong lúc tác vụ chờ xử lý. | [Đọc tài liệu](Backend/api/services/upload_pipeline.py) · [Hàng đợi](Backend/api/services/local_ai_queue.py) |

## Chạy và kiểm thử

<details>
<summary><strong>Chạy thử trên máy với Python 3.13, Node.js 22 và PowerShell</strong></summary>

Từ một bản clone mới, mở hai cửa sổ PowerShell tại thư mục gốc. Các lệnh dưới đây dùng SQLite riêng cho việc trải nghiệm cục bộ. Không cần tài khoản đám mây để thử luồng tạo thẻ thủ công.

**Cửa sổ 1 · Django API**

```powershell
Set-Location Backend
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-render.txt
$env:DJANGO_ENV = "development"
$env:DB_ENGINE = "django.db.backends.sqlite3"
$env:DB_NAME = "$PWD\.venv\demo.sqlite3"
$env:ALLOWED_HOSTS = "localhost,127.0.0.1"
$env:CORS_ALLOWED_ORIGINS = "http://localhost:5173"
$env:SECRET_KEY = .\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(64))"
.\.venv\Scripts\python.exe manage.py migrate --noinput
.\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
```

**Cửa sổ 2 · React**

```powershell
Set-Location Frontend
npm ci
$env:VITE_API_BASE_URL = "http://127.0.0.1:8000/api"
npm run dev -- --host localhost --port 5173 --strictPort
```

Mở [localhost:5173](http://localhost:5173), đăng ký tài khoản thử nghiệm rồi tạo bộ thẻ đầu tiên. Đăng nhập Google cần cùng một OAuth Web Client ID ở `VITE_GOOGLE_CLIENT_ID` và `GOOGLE_CLIENT_ID`.

</details>

<details>
<summary><strong>Kiểm thử tự động và cấu hình triển khai</strong></summary>

Bộ kiểm thử đầy đủ kiểm tra cả các thư viện cho MySQL và Google Cloud Storage. Cài cả hai tệp phụ thuộc khi chạy toàn bộ test trên máy phát triển.

```powershell
Set-Location Backend
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-render.txt
.\.venv\Scripts\python.exe manage.py test api --settings=backend_NQN.settings_test
.\.venv\Scripts\python.exe manage.py makemigrations --check --dry-run --settings=backend_NQN.settings_test
Set-Location ..\Frontend
npm ci
npm test
npm run lint
npm run build
```

- [GitHub Actions](.github/workflows/ci.yml) kiểm tra backend, migration, cấu hình production và bản build frontend.
- Cấu hình Render dùng [Gunicorn và WhiteNoise](Backend/requirements-render.txt), [PostgreSQL qua TLS](Backend/backend_NQN/settings_production.py) và bucket riêng tư qua giao thức S3. Hai endpoint kiểm tra là `/health/live/` và `/health/ready/`.
- Tạo thẻ AI qua hàng đợi cần chạy thêm `python manage.py process_ai_jobs`. Gửi OTP cần cấu hình dịch vụ email. Các lệnh chạy thử bên trên không bật hai dịch vụ này.
- Lệnh `ollama pull qwen3.5:4b` và `ollama pull qwen3.5:9b` chỉ dành cho thử nghiệm Ollama cục bộ. Cấu hình production dùng nhà cung cấp AI từ xa.

</details>

**Tài liệu bổ sung** · [Backend](Backend/README.md) · [Frontend](Frontend/README.md) · [Nguồn dữ liệu JMdict](docs/JMDICT_SOURCES.md) · [Kiểm tra trước triển khai](docs/PRODUCTION_CHECKLIST.md) · [Khôi phục phiên bản](docs/ROLLBACK_CHECKLIST.md)
