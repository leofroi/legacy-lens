<!--#include virtual="/inc_db.asp"-->
<!--#INCLUDE FILE="../missing.asp" -->
<%
If Request("archive") = "1" Then
	strActivePrefix = strTablePrefix & "A_"
Else
	strActivePrefix = strTablePrefix
End If

Set rs = LoadCustomer(Request("id"))
Response.Write "Orders from last week: " & FormatMoney(rs("TOTAL"))
Call SaveOrder(0)
conn.Execute "DELETE FROM " & strActivePrefix & "ORDERS WHERE TOTAL = 0"
rs.Close
%>
