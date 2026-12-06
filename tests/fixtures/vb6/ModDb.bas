Attribute VB_Name = "ModDb"
Option Explicit

Public conn As ADODB.Connection

Public Sub OpenConnection()
    Set conn = New ADODB.Connection
    conn.Open "DRIVER={MySQL ODBC 5.3 ANSI Driver};" _
        & "SERVER=localhost;" _
        & "UID=shop;" _
        & "PWD=s3cr3t-pass;"
End Sub
