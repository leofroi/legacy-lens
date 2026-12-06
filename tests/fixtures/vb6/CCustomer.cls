VERSION 1.0 CLASS
BEGIN
  MultiUse = -1  'True
  Persistable = 0  'NotPersistable
END
Attribute VB_Name = "CCustomer"
Attribute VB_GlobalNameSpace = False
Option Explicit

Private mName As String

Public Property Get Name() As String
Attribute Name.VB_UserMemId = 0
    Name = mName
End Property

Private Sub Class_Initialize()
    mName = ""
End Sub
