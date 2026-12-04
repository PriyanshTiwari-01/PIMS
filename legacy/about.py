import customtkinter as ctk

class AboutUs(ctk.CTkFrame):
    def __init__(self, parent, show_page_callback):
        super().__init__(parent)
        self.show_page = show_page_callback

        # Title Frame
        title_frame = ctk.CTkFrame(self, fg_color='#010c48', corner_radius=10)
        title_frame.pack(side='top', fill='x')

        # Title Label
        title_label = ctk.CTkLabel(
            title_frame,
            text="ABOUT US",
            font=("Times New Roman", 28, "bold"),
            text_color="powderblue"
        )
        title_label.pack(pady=20)

        # Back to Dashboard Button
        back_button = ctk.CTkButton(title_frame, text='Back to Dashboard', 
                                    font=("Times New Roman", 20, "bold"), 
                                    command=lambda: self.show_page('dashboard'))
        back_button.pack(pady=10)

        # Main Content Frame
        content_frame = ctk.CTkFrame(self, fg_color="white", corner_radius=15)
        content_frame.pack(fill="both", expand=True, padx=20, pady=20)

        # Description
        description = (
            "Welcome to the **Pharmacy Inventory Management System**! 🚀\n\n"
            "This system is designed to help pharmacies efficiently manage their stock, track expiry dates, and ensure smooth operations. "
            "Our goal is to provide a user-friendly interface that simplifies inventory handling, minimizes errors, and optimizes workflow.\n\n"
            "📌 **Features:**\n"
            "✔ Real-time stock alerts\n"
            "✔ Expiry date tracking\n"
            "✔ Seamless inventory management\n"
            "✔ Data-driven analytics\n\n"
            "🔹 **Developed by:** Priyansh Tiwari\n"
            "🔹 **Version:** 1.0.0\n\n"
            "Thank you for using our system! 😊"
        )

        desc_label = ctk.CTkLabel(content_frame, text=description, 
                                  font=("Arial", 16), justify="left", wraplength=800)
        desc_label.pack(pady=20, padx=20)

