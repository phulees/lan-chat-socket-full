# LAN Chat & File Sharing

Bản tham khảo hoàn chỉnh cho đồ án socket của nhóm. Mỗi người chạy cùng một chương trình. Ứng dụng tự tìm người dùng qua UDP broadcast, nhắn tin qua TCP và gửi tệp trên kết nối TCP riêng.

## Cài đặt

Mở Terminal trong thư mục đã clone. Dùng Python 3.10 trở lên.

```powershell
python -m pip install -r requirements.txt
```

Nếu máy dùng lệnh `py`, thay `python` bằng `py`.

## Xem sản phẩm trên một máy

Mở hai terminal ở cùng thư mục và chạy lần lượt:

```powershell
python lanchat.py --name Phu --port 5001 --udp-port 9998 --local-peer-port 9999 --downloads downloads-phu
```

```powershell
python lanchat.py --name Minh --port 5002 --udp-port 9999 --local-peer-port 9998 --downloads downloads-minh
```

1. Đợi thông báo Minh xuất hiện, rồi gõ `/list` trong cửa sổ Phu.
2. Phu gõ `/chat Minh`, rồi nhập `Chào Minh!`. Minh sẽ thấy thông báo có tin chưa đọc. Minh gõ `/chat Phu` để xem tin và nhắn lại.
3. Tạo tệp `demo.txt` trong thư mục dự án. Phu gõ `/send demo.txt`. Minh kiểm tra `downloads-minh/demo.txt`. Nếu gửi lại cùng tên, chương trình thêm số vào tên tệp.
4. Minh gõ `/status away`. Đợi tối đa khoảng 3 giây rồi chạy `/list` ở cửa sổ Phu.
5. Minh gõ `/quit`. Phu sẽ thấy thông báo offline khoảng 10 giây tính từ gói UDP gần nhất.

Trên một máy, hai phiên gửi UDP trực tiếp tới nhau qua loopback ở hai cổng khác nhau. Trên hai máy, ứng dụng dùng UDP broadcast.

## Chạy trên hai máy cùng Wi-Fi

Mỗi máy chạy một lệnh với tên riêng, ví dụ `python lanchat.py --name Phu` và `python lanchat.py --name Minh`. Mặc định hai máy dùng UDP 9999 và TCP 5000. Nếu Windows Firewall hỏi, cho phép Python trên mạng riêng mà nhóm dùng để thử. Nếu Wi-Fi chặn broadcast hoặc cô lập các máy, thử một mạng LAN khác hoặc cấu hình địa chỉ broadcast của mạng bằng `--broadcast`.

## Lệnh trong ứng dụng

| Lệnh | Tác dụng |
|---|---|
| `/list` | Hiện tên, IP, cổng TCP và trạng thái người đang online |
| `/chat Minh` hoặc `/chat 1` | Chọn người chat và hiện tin chưa đọc |
| Nội dung bình thường | Gửi tin cho người đã chọn |
| `/send "C:\\Tai lieu\\demo.pdf"` | Gửi tệp, có phần trăm tiến độ |
| `/leave` | Đóng cuộc chat đang chọn |
| `/status online` hoặc `/status away` | Đổi trạng thái xuất hiện trong danh sách |
| `/help` | Hiện các lệnh |
| `/quit` | Thoát |

## Kiến trúc và giao thức

- UDP gửi một datagram JSON mỗi 3 giây, gồm ID phiên, tên, cổng TCP và trạng thái. Bên nhận lấy IP nguồn từ socket và bỏ peer sau 10 giây không thấy gói mới.
- TCP đóng gói mỗi thông điệp bằng 4 byte độ dài big-endian, sau đó là JSON UTF-8. Bộ nhận đọc đủ số byte trước khi giải mã. Kết nối chat dùng các thông điệp `chat`, `msg` và `bye`.
- Kết nối gửi tệp có header `file` (tên người gửi, tên tệp, số byte), sau đó là các byte của tệp. Bên nhận ghi vào tệp tạm và trả `saved` sau khi lưu thành công. Giới hạn tệp của bản tham khảo là 1 GiB.
- Các luồng phát UDP, nghe UDP, chờ TCP và nhận/gửi dữ liệu chạy riêng. Một khóa bảo vệ danh sách peer, kết nối và tin chưa đọc. `prompt_toolkit` giữ dòng đang nhập khi thông tin mới được in lên màn hình.
- Ứng dụng dành cho LAN tin cậy. Tin nhắn và tệp truyền trực tiếp, không mã hóa hoặc xác thực danh tính.

[Đề đồ án](https://drive.google.com/file/d/1Mw-cId9qn17EVoYkWky_ZWPF7eURIIPM/view)


