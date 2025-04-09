import customtkinter as ctk
from tkinter import messagebox
from datetime import datetime, timedelta
from PIL import Image

class StockAlert(ctk.CTkFrame):
    def __init__(self, parent, show_page_callback, db):
        super().__init__(parent)
        self.db = db  # Store the database instance
        self.show_page = show_page_callback

        # Title Frame
        title_frame = ctk.CTkFrame(self, fg_color='#010c48', corner_radius=10)
        title_frame.pack(side='top', fill='x')

                # Logo/Image
        img = ctk.CTkImage(light_image=Image.open('icon2.png'), size=(60, 60))
        img_label = ctk.CTkLabel(title_frame, text='', image=img, bg_color='#010c48', corner_radius=10)
        img_label.grid(row=0, column=0, padx=15, pady=10, sticky="w")

        # Title Label
        title_label = ctk.CTkLabel(
            title_frame, 
            text="INVENTORY MANAGEMENT SYSTEM: Stocks Alert", 
            font=("Times New Roman", 24, "bold"), 
            text_color="powderblue", bg_color='#010c48' , corner_radius=0
        )
        title_label.grid(row=0, column=1, padx=20, pady=20, sticky="w")
        
                # Back to Dashboard Button
        back_button = ctk.CTkButton(title_frame, text='Back to Dashboard', font=("Times New Roman", 24, "bold"), corner_radius=15, bg_color='#010c48', command=lambda: self.show_page('dashboard'))
        back_button.grid(row=0, column=2, padx=15, pady=10, sticky="e")
        
        title_frame.columnconfigure(1, weight=1)  # Expands the title to take available space


        # Alerts Frame
        self.alert_frame = ctk.CTkFrame(self, fg_color='white', corner_radius=10)
        self.alert_frame.pack(fill='both', expand=True, padx=20, pady=20)
        
        # Table Headers
        headers = ["Medicine Name", "Stock", "Expiry Date", "Status"]
        for col, text in enumerate(headers):
            ctk.CTkLabel(self.alert_frame, text=text, font=("Arial", 16, "bold"), text_color="black").grid(row=0, column=col, padx=20, pady=5)

        self.populate_alerts()

        refresh_button = ctk.CTkButton(self, text="Refresh Alerts", command=self.populate_alerts)
        refresh_button.pack(pady=10)

    def populate_alerts(self):
        """Fetch medicine stock details and display alerts dynamically."""
        medicines = self.db.fetch_medicines()  # ✅ Fetch from database
        today = datetime.today().date()
        one_month_ahead = today + timedelta(days=30)
        critical_alerts = []

        # Clear previous data (excluding headers)
        for widget in self.alert_frame.winfo_children():
            if int(widget.grid_info()["row"]) > 0:
                widget.destroy()

        # Column widths for better alignment
        headers = ["Medicine Name", "Stock", "Expiry Date", "Status"]
        for col, text in enumerate(headers):
            label = ctk.CTkLabel(self.alert_frame, text=text, font=("Arial", 16, "bold"), text_color="white", fg_color="#003366", corner_radius=5)
            label.grid(row=0, column=col, padx=5, pady=5, ipadx=10, ipady=5, sticky="nsew")

        # Loop through medicines and categorize them
        for row, med in enumerate(medicines, start=1):
            med_id, name, batch_no, form, manufactured_date, expiry_date, price, stock = med

            expiry_date = datetime.strptime(expiry_date, "%d-%m-%Y").date()
            status = "✔ In Stock"
            text_color = "green"

            # **Check Expiry First**
            if expiry_date < today:
                status = "❌ Expired"
                text_color = "red"
                critical_alerts.append(f"{name} has EXPIRED!")
            elif expiry_date <= one_month_ahead:
                status = "⚠ Expiring Soon"
                text_color = "orange"

            # **Then Check Stock**
            if stock == 0:
                status = "❌ Out of Stock"
                text_color = "red"
                critical_alerts.append(f"{name} is OUT OF STOCK!")
            elif stock < 5 and "Expired" not in status:  # ✅ Prevents expired items from being marked as low stock
                status = "⚠ Low Stock"
                text_color = "orange"

            # Populate the alert table with proper spacing
            data = [name, str(stock), expiry_date.strftime("%d-%m-%Y"), status]
            for col, text in enumerate(data):
                label = ctk.CTkLabel(self.alert_frame, text=text, font=("Arial", 14), text_color=text_color if col == 3 else "black")
                label.grid(row=row, column=col, padx=5, pady=5, ipadx=10, ipady=5, sticky="nsew")

        # Show notification popup for critical alerts
        if critical_alerts:
            messagebox.showwarning("⚠ Stock Alert", "\n".join(critical_alerts))

        # ✅ Ensure all columns expand properly
        for col in range(4):
            self.alert_frame.columnconfigure(col, weight=1)

