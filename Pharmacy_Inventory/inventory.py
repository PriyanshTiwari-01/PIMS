import customtkinter as ctk
from PIL import Image
import tkinter as tk
from tkinter import ttk
import ttkbootstrap as tb
from database import Database
import tkinter.messagebox as messagebox  # Import this at the top
from tkinter import messagebox  # ✅ Import tkinter messagebox
import datetime

class InventoryManagement(ctk.CTkFrame):
    def __init__(self, parent, show_page_callback, db):  # Add db parameter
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
            text="INVENTORY MANAGEMENT SYSTEM: inventory manager", 
            font=("Times New Roman", 24, "bold"), 
            text_color="powderblue", bg_color='#010c48' , corner_radius=10
        )
        title_label.grid(row=0, column=1, padx=20, pady=20, sticky="w")
        
                # Back to Dashboard Button
        back_button = ctk.CTkButton(title_frame, text='Back to Dashboard', font=("Times New Roman", 24, "bold"), corner_radius=15, bg_color='#010c48', command=lambda: self.show_page('dashboard'))
        back_button.grid(row=0, column=2, padx=15, pady=10, sticky="e")
        
        title_frame.columnconfigure(1, weight=1)  # Expands the title to take available space

        # Main Content Frame
        self.main_frame = ctk.CTkFrame(self)
        self.main_frame.pack(fill="both", expand=True, padx=20, pady=20)

        # Top Frame (Treeview)
        self.top_frame = ctk.CTkFrame(self.main_frame)
        self.top_frame.pack(side='top', fill='x', padx=5)

        # Tree Frame
        tree_frame = ctk.CTkFrame(self.top_frame)
        tree_frame.pack(fill='both', expand=True)
        tree_frame.columnconfigure(0, weight=1)
        tree_frame.columnconfigure(1, weight=0)

        # Treeview
        columns = ("ID", "Name", "Batch No", "Form", "Manufactured date", "Expiry Date", "Price", "Quantity")
        self.tree = ttk.Treeview(tree_frame, columns=columns, show="headings", height=17)
        for col in columns:
            self.tree.heading(col, text=col)
            self.tree.column(col, anchor="center", width=120)

        self.tree.grid(row=0, column=0, sticky='nsew')
        self.tree.bind("<ButtonRelease-1>", self.on_tree_select)
        
        scrollbar = ttk.Scrollbar(tree_frame, orient='vertical', command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)
        scrollbar.grid(row=0, column=1, sticky='ns')

        self.load_data()  # Load medicines when the UI starts

        # Bottom Frame (Menu and Content)
        self.bottom_frame = ctk.CTkFrame(self.main_frame)
        self.bottom_frame.pack(fill="both", expand=True)

        # Configure grid for bottom_frame
        self.bottom_frame.grid_rowconfigure(0, weight=1)  # Allow rows to expand
        self.bottom_frame.grid_columnconfigure(0, weight=0)  # Fixed width for menu_frame
        self.bottom_frame.grid_columnconfigure(1, weight=1) 
        # Expand content_frame fully

        # Left Panel - Side Menu
        self.menu_frame = ctk.CTkFrame(self.bottom_frame, width=200)
        self.menu_frame.grid(row=0, column=0, sticky="ns")

        # Operations Label
        ctk.CTkLabel(self.menu_frame, text="Operations", font=("Times New Roman", 20, "bold"), text_color='#010c48').pack(pady=(10, 5))

        # Menu Buttons
        buttons = {
            "Add": ctk.CTkButton(self.menu_frame, text="Add Medicines", command=lambda: self.show_panel("add"), font=("Times New Roman", 20, "bold"), width=330),
            "Modify": ctk.CTkButton(self.menu_frame, text="Modify Medicines", command=lambda: self.show_panel("modify"), font=("Times New Roman", 20, "bold"), width=330),
            "Delete": ctk.CTkButton(self.menu_frame, text="Delete Medicines", command=lambda: self.show_panel("delete"), font=("Times New Roman", 20, "bold"), width=330)
        }
        for btn in buttons.values():
            btn.pack(fill="both", pady=5, expand=True)

        # Right Panel - Dynamic Content
        self.content_frame = ctk.CTkFrame(self.bottom_frame)
        self.content_frame.grid(row=0, column=1, sticky="nsew")

        # Configure grid for content_frame
        self.content_frame.grid_rowconfigure(0, weight=0)  # Row for search entry
        self.content_frame.grid_rowconfigure(1, weight=1)  # Row for dynamic content
        self.content_frame.grid_columnconfigure(0, weight=1)  # Allow columns to expand

        # Search Entry at the top of the content frame
        search_frame = ctk.CTkFrame(self.content_frame)
        search_frame.grid(row=0, column=0, sticky="ew", padx=10, pady=10)
        self.search_entry = ctk.CTkEntry(search_frame, placeholder_text="Search Medicines")
        self.search_entry.pack(side="left", fill="x", expand=True, padx=(0, 5))
        self.search_entry.bind("<Return>", lambda event: self.search_medicine())
        ctk.CTkButton(search_frame, text="Search", command=self.search_medicine).pack(side="right")

        self.current_panel = None
        self.load_data()  # Load medicines when the UI starts

    # The rest of the methods remain unchanged...
    def load_data(self):
        """Fetch medicine records and update the treeview table."""
        for row in self.tree.get_children():
            self.tree.delete(row)  # Clear existing data

        records = self.db.fetch_medicines()  # Fetch data from the database
        for record in records:
            self.tree.insert("", "end", values=record)  # Insert into Treeview

    def show_panel(self, panel_name):
        """Show the selected panel (Add, Modify, Delete)."""
        if self.current_panel:
            self.current_panel.grid_forget()  # Use grid_forget instead of pack_forget

        if panel_name == "add":
            self.current_panel = self.add_panel()
        elif panel_name == "modify":
            self.current_panel = self.modify_panel()
        elif panel_name == "delete":
            self.current_panel = self.delete_panel()

        self.current_panel.grid(row=1, column=0, sticky="nsew")  # Use grid for dynamic content

    def add_panel(self):
        """Create the Add Medicine panel."""
        panel = ctk.CTkFrame(self.content_frame)
        panel.grid(row=1, column=0, sticky="nsew")  # Use grid for dynamic content

        ctk.CTkLabel(panel, text="Add Medicine", font=("Arial", 20, "bold")).pack(pady=10)

        fields_container = ctk.CTkFrame(panel)
        fields_container.pack(fill="both", expand=True, padx=10, pady=10)

        left_frame = ctk.CTkFrame(fields_container)
        left_frame.pack(side="left", fill="both", expand=True, padx=5, pady=5)

        right_frame = ctk.CTkFrame(fields_container)
        right_frame.pack(side="right", fill="both", expand=True, padx=5, pady=5)

        add_fields = [
            ("ID", "Enter Medicine ID"),
            ("Name", "Enter Medicine Name"),
            ("Batch No", "Enter Batch Number"),
            ("Form of Medicine", "Enter Form of Med"),
            ("Manufactured Date", "Enter Manufactured Date"),
            ("Expiry Date", "Enter Expiry Date"),
            ("Price", "Enter Price"),
            ("Quantity", "Enter Quantity")
        ]

        self.add_entries = {}
        for i, (field, placeholder) in enumerate(add_fields):
            if i < 4:
                parent_frame = left_frame
            else:
                parent_frame = right_frame

            frame = ctk.CTkFrame(parent_frame)
            frame.pack(fill ='x', padx=10, pady=5, expand=True)

            label = ctk.CTkLabel(frame, text=field, font=("Arial", 14))
            label.pack(side='left', padx=5)

            if field == 'Form of Medicine':
                combobox = ctk.CTkComboBox(
                    frame,
                    values=["Tablet", "Capsule", "Syrup", "Injection", "Cream", "Ointment", "Gel", "Inhaler", "Patch", "Drops", "Suppository", "IV Fluid"],
                    state='readonly'
                )
                combobox.pack(side='right', fill='x', expand=True, padx=5)
                self.add_entries[field] = combobox
            elif field in ['Manufactured Date', 'Expiry Date']:
                mydate = tb.DateEntry(frame, bootstyle='danger', dateformat='%d-%m-%Y')
                mydate.pack(side='right', fill='x', expand=True, padx=5)
                self.add_entries[field] = mydate
            else:
                entry = ctk.CTkEntry(frame, placeholder_text=placeholder, font=("Arial", 14))
                entry.pack(side='right', fill='x', expand=True, padx=5)
                self.add_entries[field] = entry

        submit_add_button = ctk.CTkButton(panel, text="Submit", font=("Arial", 16), fg_color="green", command=self.add_medicine)
        submit_add_button.pack(fill='x', padx=10, pady=10)

        return panel
    def validate_inputs(self):
        """Validate user inputs before adding medicine."""
        errors = []
        now = datetime.datetime.now().strftime("%d-%m-%Y")  # Get today's date

        # 🔴 Check Name
        if not self.add_entries["Name"].get().strip():
            errors.append("Name cannot be empty.")

        # 🔴 Check Batch No
        if not self.add_entries["Batch No"].get().strip():
            errors.append("Batch number is required.")

        # 🔴 Check Form
        if not self.add_entries["Form of Medicine"].get().strip():
            errors.append("Please select a form of medicine.")

        # 🔴 Check Price
        try:
            float(self.add_entries["Price"].get().strip())
        except ValueError:
            errors.append("Price must be a valid number.")

        # 🔴 Check Quantity
        try:
            int(self.add_entries["Quantity"].get().strip())
        except ValueError:
            errors.append("Quantity must be an integer.")

        # 🔴 Check Dates
        try:
            manuf_date = datetime.datetime.strptime(self.add_entries["Manufactured Date"].entry.get(), "%d-%m-%Y")
            expiry_date = datetime.datetime.strptime(self.add_entries["Expiry Date"].entry.get(), "%d-%m-%Y")
            today = datetime.datetime.strptime(now, "%d-%m-%Y")

            if manuf_date > today:
                errors.append("Manufactured Date cannot be in the future.")

            if expiry_date <= manuf_date:
                errors.append("Expiry Date must be after Manufactured Date.")

        except ValueError:
            errors.append("Invalid date format. Use DD-MM-YYYY.")

        if errors:
            messagebox.showerror("Validation Errors", "\n".join(errors))  # 🚨 Show popup for errors
            return False  
        return True  


    def add_medicine(self):
        """Add a new medicine after validation."""
        if not self.validate_inputs():  
            return  

        try:
            values = {
                "name": self.add_entries["Name"].get(),
                "batch_no": self.add_entries["Batch No"].get(),
                "form": self.add_entries["Form of Medicine"].get(),
                "manufactured_date": self.add_entries["Manufactured Date"].entry.get(),
                "expiry_date": self.add_entries["Expiry Date"].entry.get(),
                "price": float(self.add_entries["Price"].get()),
                "quantity": int(self.add_entries["Quantity"].get())
            }

            self.db.add_medicine(**values)  
            self.load_data()  
            messagebox.showinfo("Success", "✅ Medicine added successfully!")  # ✅ Success popup

        except Exception as e:
            messagebox.showerror("Error", f"❌ Error adding medicine: {e}")  



    def modify_panel(self):
        """Create the Modify Medicine panel."""
        self.modify_entries = {}  # ✅ Create dictionary to store modify entries
        panel = ctk.CTkFrame(self.content_frame)
        panel.grid(row=1, column=0, sticky="nsew")  # Use grid for dynamic content

        ctk.CTkLabel(panel, text="Modify Medicine", font=("Arial", 20, "bold")).pack(pady=10)

        search_frame = ctk.CTkFrame(panel)
        search_frame.pack(fill="x", padx=10, pady=10)

        self.search_entry = ctk.CTkEntry(search_frame, placeholder_text="Search by Medicine ID or Name")
        self.search_entry.pack(side="left", fill="x", expand=True, padx=(0, 5))

        search_button = ctk.CTkButton(search_frame, text="Search", command=self.search_medicine)


        search_button.pack(side="right")

        fields_container = ctk.CTkFrame(panel)
        fields_container.pack(fill="both", expand=True, padx=10, pady=10)

        left_frame = ctk.CTkFrame(fields_container)
        left_frame.pack(side="left", fill="both", expand=True, padx=5, pady=5)

        right_frame = ctk.CTkFrame(fields_container)
        right_frame.pack(side="right", fill="both", expand=True, padx=5, pady=5)

        modify_fields = [
            ("Medicine ID", "Enter Medicine ID"),  # This is the first field for ID
            ("New Name (Optional)", "Enter New Medicine Name"),
            ("New Batch No (Optional)", "Enter New Batch Number"),
            ("New Form of Medicine (Optional)", "Enter New Form"),
            ("New Manufactured Date (Optional)", "Enter New Manufactured Date"),
            ("New Expiry Date (Optional)", "Enter New Expiry Date"),
            ("New Price (Optional)", "Enter New Price"),
            ("New Quantity (Optional)", "Enter New Quantity")
        ]

        self.modify_entries = {}
        for i, (field, placeholder) in enumerate(modify_fields):
            if i < 4:
                parent_frame = left_frame
            else:
                parent_frame = right_frame

            frame = ctk.CTkFrame(parent_frame)
            frame.pack(fill='x', padx=10, pady=5, expand=True)

            label = ctk.CTkLabel(frame, text=field, font=("Arial", 14))
            label.pack(side='left', padx=5)

            if field == 'New Form of Medicine (Optional)':
                combobox = ctk.CTkComboBox(
                    frame,
                    values=["Tablet", "Capsule", "Syrup", "Injection", "Cream", "Ointment", "Gel", "Inhaler", "Patch", "Drops", "Suppository", "IV Fluid"],
                    state='readonly'
                )
                combobox.pack(side='right', fill='x', expand=True, padx=5)
                self.modify_entries[field] = combobox
            elif field in ['New Manufactured Date (Optional)', 'New Expiry Date (Optional)']:
                mydate = tb.DateEntry(frame, bootstyle='danger', dateformat='%d-%m-%Y')
                mydate.pack(side='right', fill='x', expand=True, padx=5)
                self.modify_entries[field] = mydate
            else:
                entry = ctk.CTkEntry(frame, placeholder_text=placeholder, font=("Arial", 14))
                entry.pack(side='right', fill='x', expand=True, padx=5)
                self.modify_entries[field] = entry

        submit_modify_button = ctk.CTkButton(panel, text="Modify", font=("Arial", 16), fg_color="orange", command=self.update_medicine)
        submit_modify_button.pack(fill='x', padx=10, pady=10)

        return panel

    def search_medicine(self):
        search_term = self.search_entry.get().strip()
        if not search_term:
            messagebox.showwarning("Warning", "Please enter a search term!")
            return

        self.tree.selection_remove(self.tree.selection())  # ✅ Clear previous selection
        found_item = None  # ✅ Store the found item

        for item in self.tree.get_children():
            values = self.tree.item(item, "values")  # Get row data

            # ✅ Check if search term matches **exactly** in ID or Name (case-insensitive)
            if (values and (search_term.lower() == str(values[0]).lower()  # ID match
                            or search_term.lower() in str(values[1]).lower())):  # Name match
                found_item = item
                break  # ✅ Stop at the first exact match

        if found_item:
            self.tree.selection_set(found_item)  # ✅ Highlight the correct row
            self.tree.focus(found_item)  # ✅ Set focus on it
            self.tree.see(found_item)  # ✅ Ensure visibility
        else:
            messagebox.showwarning("Not Found", "No medicine found with the given ID or Name!")



    def update_medicine(self):
        try:
            values = {
                "med_id": int(self.modify_entries["Medicine ID"].get()),
                "name": self.modify_entries["New Name (Optional)"].get(),
                "batch_no": self.modify_entries["New Batch No (Optional)"].get(),
                "form": self.modify_entries["New Form of Medicine (Optional)"].get(),
                "manufactured_date": self.modify_entries["New Manufactured Date (Optional)"].entry.get(),  # ✅ Use entry.get()
                "expiry_date": self.modify_entries["New Expiry Date (Optional)"].entry.get(),  # ✅ Use entry.get()
                "price": float(self.modify_entries["New Price (Optional)"].get() or 0),
                "quantity": int(self.modify_entries["New Quantity (Optional)"].get() or 0)
            }

            if values["med_id"]:
                self.db.update_medicine(**values)  # ✅ Update in DB
                self.load_data()  # ✅ Refresh the table after update
                print("Medicine updated successfully!")  
            else:
                print("Enter Medicine ID to modify!")

        except Exception as e:
            print(f"Error updating medicine: {e}")  # Debugging output


    def on_tree_select(self, event):
        """Populate modify fields when a row is selected in the Treeview."""
        selected_item = self.tree.selection()
        if selected_item:
            item = self.tree.item(selected_item)
            values = item['values']  # Extract row values

            # Fill the modify form with the selected data
            self.modify_entries["Medicine ID"].delete(0, 'end')
            self.modify_entries["Medicine ID"].insert(0, values[0])  # ID

            self.modify_entries["New Name (Optional)"].delete(0, 'end')
            self.modify_entries["New Name (Optional)"].insert(0, values[1])  # Name

            self.modify_entries["New Batch No (Optional)"].delete(0, 'end')
            self.modify_entries["New Batch No (Optional)"].insert(0, values[2])  # Batch No

            self.modify_entries["New Form of Medicine (Optional)"].set(values[3])  # Form

            # Check for None values before inserting
            if values[4]: self.modify_entries["New Manufactured Date (Optional)"].set_date(values[4])  
            if values[5]: self.modify_entries["New Expiry Date (Optional)"].set_date(values[5])  

            self.modify_entries["New Price (Optional)"].delete(0, 'end')
            self.modify_entries["New Price (Optional)"].insert(0, values[6])  # Price

            self.modify_entries["New Quantity (Optional)"].delete(0, 'end')
            self.modify_entries["New Quantity (Optional)"].insert(0, values[7])  # Quantity

    def on_tree_select_delete(self, event):
        """Fill the delete entry and labels when a medicine is selected."""
        selected_item = self.tree.selection()
        
        if selected_item:
            item = self.tree.item(selected_item)
            values = item['values']

            # ✅ Fill the delete entry with Medicine ID
            self.delete_entry.delete(0, 'end')
            self.delete_entry.insert(0, values[0])  # Medicine ID
            
            # ✅ Update the medicine details label
            self.med_details_label.configure(text=f"Name: {values[1]}\nBatch No: {values[2]}\nForm: {values[3]}\nExpiry: {values[5]}")

                
    def delete_selected_medicine(self):
        """Delete the selected medicine from the database."""
        selected_item = self.tree.selection()
        if selected_item:
            medicine_id = self.tree.item(selected_item)['values'][0]  # Get ID from selected row
            self.db.delete_medicine(medicine_id)
            self.load_data()
        else:
            print("No medicine selected!")


    def delete_panel(self):
        """Create the Delete Medicine panel."""
        panel = ctk.CTkFrame(self.content_frame)
        panel.grid(row=1, column=0, sticky="nsew")  # Use grid for dynamic content

        ctk.CTkLabel(panel, text="Delete Medicine", font=("Arial", 20, "bold")).pack(pady=10)

        # ✅ Entry for Medicine ID
        self.delete_entry = ctk.CTkEntry(panel, placeholder_text="Enter Medicine ID")  
        self.delete_entry.pack(pady=5)

        # ✅ Bind "Enter" key to first search for medicine details
        self.delete_entry.bind("<Return>", lambda event: self.search_medicine_for_delete())

        # ✅ Label to show medicine details
        self.med_details_label = ctk.CTkLabel(panel, text="Enter Medicine ID and press Enter", font=("Arial", 14))
        self.med_details_label.pack(pady=5)

        # ✅ Delete Button (User must click this manually)
        delete_button = ctk.CTkButton(panel, text="Delete Medicine", fg_color="red", command=self.delete_medicine)
        delete_button.pack(pady=10)

        # ✅ Bind TreeView click to fill delete field & show details
        self.tree.bind("<ButtonRelease-1>", self.on_tree_select_delete)  

        return panel


    def delete_medicine(self, med_id=None):
        """Delete a medicine if found, else show an error popup."""
        if med_id is None:
            med_id = self.delete_entry.get().strip()  # Get ID from entry field

        if not med_id:
            self.med_details_label.configure(text="Please enter a Medicine ID!", text_color="red")
            return

        try:
            self.db.delete_medicine(int(med_id))  # Delete medicine from DB
            self.med_details_label.configure(text="Medicine deleted successfully!", text_color="green")
            self.load_data()  # Refresh table
            print(f"✅ Medicine {med_id} deleted!")
            self.ready_to_delete = False  # Reset flag after deletion
        except Exception as e:
            print(f"❌ Error deleting medicine: {e}")


    def search_medicine_for_delete(self):
        """Search medicine by ID on first Enter press, delete on second Enter press."""
        med_id = self.delete_entry.get().strip()

        if not med_id:
            self.med_details_label.configure(text="Please enter a Medicine ID!", text_color="red")
            return

        if hasattr(self, "ready_to_delete") and self.ready_to_delete:
            self.delete_medicine(med_id)  # ✅ Now correctly calls delete_medicine()
            return

        result = self.db.search_medicine(med_id)  # Fetch medicine details

        if result and isinstance(result, list) and isinstance(result[0], tuple):
            med_name, batch_no, exp_date = result[0][1], result[0][2], result[0][5]

            self.med_details_label.configure(
                text=f"Name: {med_name}\nBatch No: {batch_no}\nExpiry Date: {exp_date}",
                text_color="green"
            )
            print(f"🔍 Searched for: {med_id} | Found: {result[0]}")
            self.ready_to_delete = True  # ✅ Set flag to allow deletion on second Enter
        else:
            self.med_details_label.configure(text="Medicine not found!", text_color="red")
            print(f"❌ Medicine ID {med_id} not found!")


    def back_to_dashboard(self):
        """Navigate back to the dashboard."""
        self.show_page('dashboard')  # Assuming 'dashboard' is the name of the page