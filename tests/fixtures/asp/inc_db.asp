<%
strTablePrefix = "SHOP_"

Sub OpenDb()
	Set conn = Server.CreateObject("ADODB.Connection")
	conn.Open "Provider=SQLOLEDB;Data Source=db01;User ID=shop;Password=Sup3rS3cret!;"
End Sub

Function LoadCustomer(id)
	Dim strSql
	strSql = "SELECT c.NAME, o.TOTAL"
	strSql = strSql & " FROM " & strTablePrefix & "CUSTOMERS c, " & strTablePrefix & "ORDERS o"
	strSql = strSql & " WHERE c.ID = " & id
	OpenDb
	Set LoadCustomer = conn.Execute(strSql)
End Function

Sub SaveOrder(total)
	conn.Execute "INSERT INTO " & strTablePrefix & "ORDERS (TOTAL) VALUES (" & total & ")"
	conn.Execute("UPDATE " & strTablePrefix & "CUSTOMERS SET LAST_ORDER = GETDATE()")
End Sub
%>
