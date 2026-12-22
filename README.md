# MEXC AI MOBILE – DEMO

## Chạy trên máy Windows
1. Cài Python 3.11 hoặc 3.12.
2. Mở CMD tại thư mục dự án.
3. Chạy:
   ```
   py -m venv venv
   venv\Scripts\activate
   pip install -r requirements.txt
   streamlit run app.py
   ```
4. Mở `http://localhost:8501`.

## Đưa lên Streamlit Community Cloud
- Đưa `app.py` và `requirements.txt` lên một GitHub repository.
- Trên Streamlit Community Cloud chọn repository, branch và `app.py`.
- Mở link trên điện thoại Android bằng Chrome; có thể chọn Add to Home screen.

## An toàn và giới hạn
- Không có API key giao dịch và không gửi lệnh thật.
- Giao dịch chỉ là mô phỏng. Giá khớp lệnh có thể khác giá thị trường thực.
- Bản đầu quét danh sách tối đa 50 hợp đồng USDT thanh khoản cao qua ticker, sau đó phân tích sâu tối đa 15 cặp theo H1/M15/M5 để giảm tải API.
- 10 Agent hiện là các vai trò logic/rule-based, chưa phải 10 mô hình AI độc lập.
- Cloud miễn phí có thể ngủ; SQLite cục bộ trên host miễn phí có thể không bền vững qua lần khởi động lại. Không dùng bản này để chạy tiền thật.
