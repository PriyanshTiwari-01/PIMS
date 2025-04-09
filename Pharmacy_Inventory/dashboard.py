import customtkinter as ctk
import datetime  # ✅ Correct way to import the module
import time
from PIL import Image
from database import Database  # Import your database class
import sys


class Dashboard(ctk.CTkFrame):
    def __init__(self, parent, show_page_callback):
        super().__init__(parent,fg_color="#010c48")
        self.show_page = show_page_callback  
        self.pack(fill="both", expand=True)
        self.parent = parent  
        self.db = Database()  # ✅ Initialize database instance

        
    
        # 🌟 ADD TITLE LABEL INSIDE THE DASHBOARD
        title_frame=ctk.CTkFrame(self, fg_color='#010c48', corner_radius=0)
        title_frame.pack(side='top', fill='x')
        
        img=ctk.CTkImage(light_image=Image.open('icon2.png'), size= (60,60))
        img_label=ctk.CTkLabel(title_frame, text='', image=img)
        img_label.pack(side='left', padx=15)
        
        title_label = ctk.CTkLabel(
            title_frame, 
            text="INVENTORY MANAGEMENT SYSTEM", 
            font=("Times New Roman", 24, "bold"), 
            text_color="powderblue"
        )
        title_label.pack(padx=(20,0),pady=20, side='left')  # ✅ Use `pack()` instead of `grid()`

        logout_button=ctk.CTkButton(title_frame, text='LOGOUT', font=("Times New Roman", 24, "bold"), command=lambda: sys.exit())
        logout_button.pack(side='right', padx=15)
        
        # HEADER FRAME (For Welcome, Date, and Time)
        header_frame = ctk.CTkFrame(self, fg_color="white", corner_radius=10)  
        header_frame.pack(fill='x', pady=(0, 10))  # ✅ Keep `pack()`
        
        header_frame.grid_rowconfigure(0, weight=1)
        header_frame.grid_columnconfigure(0, weight=1)
        header_frame.grid_columnconfigure(1, weight=1)
        header_frame.grid_columnconfigure(2, weight=1)
        # Left-aligned: Welcome Message
        welcome_label = ctk.CTkLabel(header_frame, text="Welcome to Inventory Management System", 
                                     font=("Times New Roman", 14))
        welcome_label.grid(row=0, column=0, sticky='w', padx=(10,0), pady=2)  # ✅ Keep everything aligned properly

        # Center-aligned: Date
        self.date_label = ctk.CTkLabel(header_frame, text="Date: -- ", font=("Times New Roman", 14))
        self.date_label.grid(row=0, column=1, pady=2)  # ✅ Expands in the center

        # Right-aligned: Time
        self.time_label = ctk.CTkLabel(header_frame, text="Time: --", font=("Times New Roman", 14))
        self.time_label.grid(row=0, column=2, sticky='e', padx=10, pady=2)  # ✅ Keep it right-aligned
            
        self.update_clock()
        
        # Dashboard Label
        label = ctk.CTkLabel(self, text="Dashboard", text_color='white', font=("Arial", 20, "bold"))
        label.pack(pady=10)

        # MAIN FRAME
        main_frame = ctk.CTkFrame(self, fg_color='#010c48')
        main_frame.pack(expand=True, fill='both')
        

        # Prevent auto-resizing and set column weights
        main_frame.pack_propagate(False)
        main_frame.columnconfigure(0, weight=2)  # Left panel (Stats) - More space
        main_frame.columnconfigure(1, weight=1)  # Right panel (Buttons) - Less space

        # LEFT PANEL (STATS)
        self.left_panel = ctk.CTkFrame(main_frame, corner_radius=15, fg_color='white')
        self.left_panel.pack(side='left', fill='both', expand=True, padx=20, pady=20)

        # Stats Title
        stats_title = ctk.CTkLabel(self.left_panel, text="Inventory Statistics", font=("Open Sans", 25, "bold"))
        stats_title.pack(pady=(10, 5))  # Add some padding above and below the title

        # Frame to Hold Stats
        self.stat_frame = ctk.CTkFrame(self.left_panel, corner_radius=20)    
        self.stat_frame.pack(expand=True, fill='x')  # Centering the frame in the available space

        # ✅ Call function to update stats dynamically
        self.update_stats()


        # RIGHT PANEL (BUTTONS)
        self.right_panel = ctk.CTkFrame(main_frame, corner_radius=15, fg_color='white')
        self.right_panel.pack(side='right', fill='both', expand=True, padx=20, pady=20)

        manage_inventory_title=ctk.CTkLabel(self.right_panel,text='Manage Inventory', font=("Open Sans", 25, "bold"))
        manage_inventory_title.pack(pady=(10,5))
        button_frame = ctk.CTkFrame(self.right_panel, corner_radius=20)
        button_frame.pack(expand=True)  # Centering the frame in the available space

        buttons = [
            ("Inventory Management", lambda: self.show_page("inventory")),
            ("Stock Alerts", lambda: self.show_page("Stock Alerts")),
            ("About Us", lambda: self.show_page("about"))
                    ]

        for btn_text, command in buttons:
            btn = ctk.CTkButton(button_frame, text=btn_text, fg_color='white', text_color='black',
                                font=("Arial", 18, "bold"), height=50, corner_radius=80,
                                command=command, hover_color='#E7CD78')
            btn.pack(padx=10, pady=10, fill='both')
            

    def update_clock(self):
        current_time = time.strftime("%H:%M:%S")
        current_date = time.strftime("%d-%m-%Y")
        self.time_label.configure(text=f"Time: {current_time}")
        self.date_label.configure(text=f"Date: {current_date}")
        self.after(1000, self.update_clock)  # Refresh every 1 second        


    def update_stats(self):
        """Fetch latest statistics from the database and update UI."""
        try:
            # ✅ Fetch statistics from database
            stats_data = self.db.fetch_statistics()  # Should return (total_medicines, low_stock, expired_medicines)

            print("📊 Stats Fetched from Database:", stats_data)  # 🔍 Debugging

            if not stats_data or len(stats_data) < 3:
                total_medicines, low_stock, expired_medicines = 0, 0, 0  # Default values in case of error
            else:
                total_medicines, low_stock, expired_medicines = stats_data

            stats = [
                ("Total Medicines", total_medicines),
                ("Low Stock", low_stock),
                ("Expired Medicines", expired_medicines),
                ("Total Sales", "₹50,000")  # Placeholder, update if needed
            ]

            # ✅ Clear old labels before updating (Prevents UI stacking issues)
            for widget in self.stat_frame.winfo_children():
                widget.destroy()

            # ✅ Update the UI with new stats
            for stat, value in stats:
                frame = ctk.CTkFrame(self.stat_frame)
                frame.pack(fill='x', padx=10, pady=5)

                label = ctk.CTkLabel(frame, text=f"{stat}: {value}", font=("Arial", 18))
                label.pack(pady=10)

        except Exception as e:
            print(f"❌ Error updating statistics: {e}")
