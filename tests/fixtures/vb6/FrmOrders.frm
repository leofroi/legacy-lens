VERSION 5.00
Object = "{831FDD16-0C5C-11D2-A9FC-0000F8754DA1}#2.0#0"; "MSCOMCTL.OCX"
Begin VB.Form FrmOrders 
   Caption         =   "Orders"
   ClientHeight    =   3000
   Begin VB.CommandButton cmdSave 
      Caption         =   "Save"
      Height          =   375
   End
   Begin VB.TextBox txt_Qty 
      Height          =   285
      Index           =   0
   End
   Begin MSComctlLib.ListView lvOrders 
      Height          =   1800
      BeginProperty ColumnHeaders {BDD1F052-858B-11D1-B16A-00C0F0283628} 
         NumItems        =   1
      EndProperty
   End
End
Attribute VB_Name = "FrmOrders"
Attribute VB_GlobalNameSpace = False
Attribute VB_Creatable = False
Option Explicit

Private Sub Form_Load()
    LoadOrders
End Sub

' Saves the current order.
Private Sub cmdSave_Click()
    Dim sql As String
    sql = "INSERT INTO orders (qty) VALUES (" & txt_Qty(0).Text & ")"
    conn.Execute sql
End Sub

Private Sub txt_Qty_KeyPress(Index As Integer, KeyAscii As Integer)
    If KeyAscii = 13 Then cmdSave_Click
End Sub

Private Sub LoadOrders()
    Set rs = conn.Execute("SELECT * FROM orders")
End Sub
